"""Background job: recording or typed text -> prescription -> second look. Runs once per finished visit."""
import json
import logging
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor

import numpy as np
from sqlalchemy import delete

from app.audio import commands, journal
from app.config import SAMPLE_RATE
from app.db.core import add_revision, latest, pack, transaction, unpack
from app.db.models import Event, Patient, Revision, Tenant, Visit, ts
from app.jobs import runner
from app.providers import speech
from app.providers.llm import LLMError, get_llm
from app.rx import checks, cover, extract, handover, person
from app.rx.build import build
from app.rx.schema import HeardPerson, HeardVisit, Item, Line, Rx

log = logging.getLogger("parcha.work")
_side = ThreadPoolExecutor(12, thread_name_prefix="nodes")
AHEAD_FROM_S = 20
AGAIN = (5, 12, 0)  # seconds between tries of the second reading


def last_signed(db, visit: Visit) -> tuple[Rx | None, float | None]:
    from sqlalchemy import select
    previous = db.scalar(
        select(Visit).where(Visit.patient_id == visit.patient_id, Visit.id != visit.id, Visit.signed_at.is_not(None), Visit.created_at < visit.created_at)
        .order_by(Visit.created_at.desc()).limit(1))
    rev = previous and latest(db, previous.id, "signed")
    return (Rx.model_validate(unpack(rev.payload)["rx"]), previous.signed_at) if rev else (None, None)


def describe(patient: dict) -> str:
    """The name is needed to tell this patient's report from someone else's."""
    sex = {"M": "male", "F": "female"}.get(patient.get("sex", ""), "")
    age = f"{patient['age']:g} years" if patient.get("age") is not None else ""
    name = "" if patient.get("name", "").startswith("Walk-in") else patient.get("name", "")
    return ", ".join(x for x in (name, age, sex) if x) or "not given"


def only_called(text: str) -> bool:
    return commands.calls_next(text, True) == 0 or re.fullmatch(r"(?i)\W*(hello|hi|good (morning|afternoon|evening)|namaste|namaskaram|thank you|thanks)?( doctor| sir| madam)?\W*", text) is not None


def write(lines: list[Line], patient: dict, last: Rx | None, part: dict | None = None) -> tuple[Rx, list[Line], list, dict]:
    """Lines -> prescription for one patient. Returns the page, every line with its marks, worries, and what is unresolved."""
    llm, about = get_llm("extract"), describe(patient)
    use, cut, question = (part or {}).get("use"), (part or {}).get("from"), None
    chosen, heard = lines, None
    if use == "second":
        chosen = [x for x in lines if x.n >= cut]
    elif use == "first":
        chosen = [x for x in lines if x.n < cut]
    elif use == "all":
        about = "not given. The doctor has confirmed that every line is about this one patient"
    else:
        maybe, strong = handover.suspect(lines)
        cut = handover.ask(llm, lines) if maybe else None
        if cut is None:
            heard = extract.extract(llm, lines, about)
            said = heard.next_patient_from
            cut = said if said and lines[0].n < said <= lines[-1].n else None
            if cut is None and strong:
                question = {"from": maybe, "cut": False}
        if cut is not None:
            chosen, heard = [x for x in lines if x.n < cut], None
            # Only "Next patient, please" and a hello were recorded: nothing of another patient is here, so nothing to ask.
            question = None if all(only_called(x.text) for x in lines if x.n >= cut) else {"from": cut, "cut": True}
    heard: HeardVisit = heard or extract.extract(llm, chosen, about)
    rx, marked, worries = build(heard, chosen, last, patient.get("sex", ""), patient.get("name", ""))
    kept = {x.n: x for x in marked}
    everything = [kept.get(x.n) or x.model_copy(update={"left_out": "Next patient" if use != "second" else "Earlier patient"}) for x in lines]
    return rx, everything, worries, {"handover": question, "unclear": [u.model_dump() for u in heard.unclear if u.question.strip()],
                                     "person": heard.patient.model_dump() if heard.patient else None}


SPOKEN = {"OD": "once a day", "BD": "twice a day", "TDS": "three times a day", "QID": "four times a day", "HS": "at night", "SOS": "when needed", "STAT": "once now",
          "WEEKLY": "once a week", "ALTERNATE_DAYS": "every other day"}


def for_audit(rx: Rx, worries: list) -> str:
    """The draft as said: without what fixed rules added (generic names, dates, sources)."""
    data = rx.model_dump(exclude_defaults=True)
    for m in data.get("medicines", []):
        for k in ("generic", "lines", "heard", "by", "form", "held"):
            m.pop(k, None)
        pattern, code = m.pop("pattern", ""), m.pop("frequency", "")
        amounts = pattern.split("-") if pattern else []
        if re.fullmatch(r"(?i)(1|one)( (tab|cap)\w*)?", m.get("dose", "")):
            m.pop("dose")
        unit = " units" if m.get("dose") == "units" and amounts else ""
        if unit:
            m.pop("dose")
        if len(amounts) == 3 and len(set(amounts) - {"0"}) > 1:  # unequal doses were certainly said
            m["how_often"] = ", ".join(f"{when} {a}{unit}" for when, a in zip(("morning", "noon", "night"), amounts, strict=True) if a != "0")
        elif code:
            m["how_often"] = SPOKEN.get(code, code.lower())
            if code == "OD" and pattern == "1-0-0":  # only ever set when "morning" was said
                m["how_often"] += ", in the morning"
        if "strength" in m:  # the unit may be ours
            m["strength"] = re.sub(r"\s*(mg|mcg|IU)$", "", m["strength"])
    data.pop("language", None)
    status = data.pop("allergy_status", None)
    if status == "none":
        data["allergies"] = "The patient says there are none"
    for d in data.get("diagnosis", []):  # our own wording for "looks like", not something to verify
        d["text"] = d["text"].replace(" (provisional)", "")
    data.get("follow_up", {}).pop("date", None)
    for part in data.values():
        for x in part if isinstance(part, list) else ():
            if isinstance(x, dict):
                x.pop("quiet", None)
    data["patient_worries_shown_separately"] = [w.text for w in worries]
    return json.dumps(data, ensure_ascii=False)


def second_reading(rx: Rx, lines: list[Line], worries: list, patient: dict, concepts: Future) -> tuple[list, Rx]:
    """What is wrong with the draft, and everything the second model would add. `cover.additions` decides what goes in."""
    missing: list = []
    try:
        missing = cover.uncovered(concepts.result(timeout=45), rx, lines, " ".join([describe(patient), *(w.text for w in worries)]))
    except (LLMError, TimeoutError) as exc:
        log.warning("concept list unavailable: %s", getattr(exc, "code", "TIMEOUT"))
    problems, more = extract.audit(get_llm("audit"), lines, for_audit(rx, worries), missing)
    more = cover.denials(missing, more.model_copy(update={"left_out": [], "same_as_last": None}))
    return problems, build(more, lines, None, patient.get("sex", ""), patient.get("name", ""))[0]


def whole(lines: list[Line], patient: dict) -> dict:
    """Everything the app does with a conversation, in one call. For the benchmarks."""
    concepts = _side.submit(extract.nodes, get_llm("audit"), lines)
    first, lines, worries, opened = write(lines, patient, None)
    heard = opened.pop("person")
    said = person.spoken(HeardPerson.model_validate(heard) if heard else None, lines)
    filled, differs = person.fill(patient, said)
    problems, extra = second_reading(first, lines, worries, patient | filled, concepts)
    new, doubts = cover.additions(extra, lines, first)
    rx, slip = cover.put(first, new), patient | filled
    found = checks.run(rx, lines, problems + doubts, slip.get("age"), sex=slip.get("sex", ""), differs=differs, drafted=rx.model_dump_json(), **opened)
    return {"first": first, "rx": rx, "new": new, "lines": lines, "worries": worries, "found": found, "said": said, "slip": slip, "doubts": doubts, "problems": problems}


def _quiet(pcm: bytes, at: float) -> bool:
    """Nobody spoke after this second."""
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    size = SAMPLE_RATE // 4
    levels = np.sqrt((x[: len(x) // size * size].reshape(-1, size) ** 2).mean(axis=1)) if len(x) >= size else np.zeros(1)
    k = int(at * SAMPLE_RATE) // size
    body, tail = levels[:k], levels[k + 1 :]
    return not len(tail) or not len(body) or bool(np.sort(tail)[-2:].mean() < max(0.003, 0.15 * np.percentile(body, 90)))


def drop_ahead(db, visit_id: str) -> None:
    db.execute(delete(Revision).where(Revision.visit_id == visit_id, Revision.kind == "ahead"))


def _use_ahead(db, visit_id: str, audio: journal.Assembled) -> dict | None:
    """The page written while they were still talking, if nothing was said since and nothing was taken out."""
    rev = latest(db, visit_id, "ahead")
    if rev is None:
        return None
    was = unpack(rev.payload)
    drop_ahead(db, visit_id)
    then, now = was["parts"], [list(p) for p in audio.parts]
    same = len(now) >= len(then) and now[: len(then) - 1] == then[:-1] and now[len(then) - 1][0] == then[-1][0] and now[len(then) - 1][1] >= then[-1][1] - 0.01
    return was if same and _quiet(audio.pcm, was["seconds"]) else None


def look_ahead(visit_id: str) -> dict | None:
    """Writes the page while the visit is still being recorded. Never shown as final; kept only if it is still true at the end."""
    with transaction() as db:
        visit = db.get(Visit, visit_id)
        patient, (last, _) = unpack(db.get(Patient, visit.patient_id).data), last_signed(db, visit)
        epoch, audio = visit.current_epoch, journal.assemble(db, visit_id)
    if visit.state != "recording" or audio.seconds < AHEAD_FROM_S:
        return None
    lines, model = speech.transcribe(audio.pcm, audio.parts)
    if not lines:
        return None
    rx, marked, worries, opened = write(lines, patient, last)
    with transaction() as db:
        visit = db.get(Visit, visit_id, with_for_update=True)
        if visit is None or visit.state != "recording" or visit.current_epoch != epoch:
            return None  # paused or finished meanwhile: some of these words may have been withdrawn
        drop_ahead(db, visit_id)
        add_revision(db, visit_id, "ahead", {"seconds": audio.seconds, "parts": [list(p) for p in audio.parts], "model": model, "patient": patient,
                                             "heard": [x.model_dump() for x in lines], "rx": rx.model_dump(), "lines": [x.model_dump() for x in marked],
                                             "worries": [w.model_dump() for w in worries], "open": opened})
    return {"rx": rx.model_dump(), "seconds": round(audio.seconds), "another": bool(opened["handover"]), "patient": person.fill(patient, person.spoken(_person(opened), marked))[0]}


def _person(opened: dict):
    return HeardPerson.model_validate(opened["person"]) if opened.get("person") else None


def process(ctx: runner.Context, visit_id: str) -> None:
    started = time.monotonic()
    ready = None
    with transaction() as db:
        visit = db.get(Visit, visit_id)
        if visit is None or visit.state != "working":
            raise runner.StaleJob()
        run, heard = visit.run_no, latest(db, visit_id, "heard")
        said = unpack(heard.payload) if heard else None
        if said and said.get("run") != run:
            said = None
        patient, doctor = unpack(db.get(Patient, visit.patient_id).data), unpack(db.get(Tenant, visit.tenant_id).profile).get("doctor", "")
        last, _ = last_signed(db, visit)
        audio = None if said else journal.assemble(db, visit_id)
        if audio and (ready := _use_ahead(db, visit_id, audio)):
            said = {"run": run, "lines": ready["heard"], "model": ready["model"], "seconds": audio.seconds, "lost": round(audio.lost_seconds, 1),
                    "pauses": max(0, len(audio.parts) - 1), "took": 0.0}
            add_revision(db, visit_id, "heard", said)
            if ready["patient"] != patient:
                ready = None  # the slip was corrected: the words stand, the page is written again

    if said is None:
        if audio.seconds < 1:
            raise runner.PermanentError("NO_AUDIO")
        ctx.step("listening")
        try:
            lines, model = speech.transcribe(audio.pcm, audio.parts)
        except speech.SpeechUnavailable:
            raise runner.Busy("SPEECH_BUSY") from None
        said = {"run": run, "lines": [x.model_dump() for x in lines], "model": model, "seconds": audio.seconds,
                "lost": round(audio.lost_seconds, 1), "pauses": max(0, len(audio.parts) - 1), "took": round(time.monotonic() - started, 1)}
        with transaction() as db:
            ctx.guard(db)
            add_revision(db, visit_id, "heard", said)
    lines = [Line.model_validate(x) for x in said["lines"]]
    if not lines:
        raise runner.PermanentError("NO_SPEECH")

    ctx.step("writing")
    wrote = time.monotonic()
    concepts = _side.submit(extract.nodes, get_llm("audit"), lines)  # reads the same words without seeing the draft
    if ready:
        rx, lines, open_questions = Rx.model_validate(ready["rx"]), [Line.model_validate(x) for x in ready["lines"]], ready["open"]
        worries = [Item.model_validate(w) for w in ready["worries"]]
    else:
        try:
            rx, lines, worries, open_questions = write(lines, patient, last, said.get("part"))
        except LLMError as exc:
            if exc.code == "BLOCKED":
                raise runner.PermanentError(exc.code) from None
            raise runner.Busy("WRITING_BUSY") from None
    filled, differs = person.fill(patient, person.spoken(_person(open_questions), lines, doctor))
    analysis = {"run": run, "lines": [x.model_dump() for x in lines], "worries": [w.model_dump() for w in worries], "draft": rx.model_dump(),
                **open_questions, "findings": [], "second_look": "running", "lost": said.get("lost", 0), "pauses": said.get("pauses", 0), "seconds": said.get("seconds"),
                "filled": sorted(filled), "differs": differs,
                "listen_s": said.get("took"), "write_s": round(time.monotonic() - wrote, 1), "prompt": extract.PROMPT_VERSION}
    with transaction() as db:
        ctx.guard(db)
        visit = db.get(Visit, visit_id, with_for_update=True)
        if visit.state != "working" or visit.run_no != run:
            raise runner.StaleJob()
        if filled:
            owner = db.get(Patient, visit.patient_id, with_for_update=True)
            now = unpack(owner.data)
            owner.data = pack(now | person.fill(now, filled)[0])
            db.add(Event(tenant_id=visit.tenant_id, visit_id=visit_id, type="patient.filled", data={"fields": sorted(filled)}))
        add_revision(db, visit_id, "analysis", analysis)
        visit.page = pack({"rx": rx.model_dump(), "ok": []})
        visit.version += 1
        visit.state, visit.checking, visit.ready_at, visit.error_code = "ready", True, ts(), None

    ctx.step("checking")  # the doctor is already reading while the second model compares
    extra = Rx()
    for wait in AGAIN:  # a busy service often answers a few seconds later; the doctor can already read and edit
        try:
            problems, extra = second_reading(rx, lines, worries, patient | filled, concepts)
            analysis["findings"], analysis["second_look"] = [f.model_dump() for f in problems], "done"
            break
        except LLMError as exc:
            log.warning("second look unavailable: %s", exc.code)
            analysis["second_look"] = "unavailable"
            time.sleep(wait)
            ctx.step("checking")
    with transaction() as db:
        ctx.guard(db)
        visit = db.get(Visit, visit_id, with_for_update=True)
        if visit.run_no != run:
            raise runner.StaleJob()
        now = unpack(latest(db, visit_id, "analysis").payload)
        analysis["handover"] = now.get("handover")  # the doctor may have answered meanwhile
        page = unpack(visit.page)
        current = Rx.model_validate(page["rx"])
        new, doubts = cover.additions(extra, lines, rx, current)
        analysis["findings"] += [f.model_dump() for f in doubts]
        if cover.count(new):
            if visit.state == "ready":
                # `grew` lets a window that has not seen these yet save its own edit without losing either.
                visit.page = pack(page | {"rx": cover.put(current, new).model_dump(), "grew": {"from": visit.version, "rx": new.model_dump()}})
                visit.version += 1
                analysis["draft"] = cover.put(rx, new).model_dump()
            else:
                analysis["late"], analysis["late_rx"] = cover.count(new), new.model_dump()
        analysis["added"] = cover.count(new)
        add_revision(db, visit_id, "analysis", analysis)
        visit.checking = False

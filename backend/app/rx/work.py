"""Background job: recording or typed text -> prescription -> second look. Runs once per finished visit."""
import json
import logging
import re
import time

from app.audio import journal
from app.db.core import add_revision, latest, pack, transaction, unpack
from app.db.models import Patient, Visit, ts
from app.jobs import runner
from app.providers import speech
from app.providers.llm import LLMError, get_llm
from app.rx import extract, handover
from app.rx.build import build
from app.rx.schema import HeardVisit, Line, Rx

log = logging.getLogger("parcha.work")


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
            chosen, heard, question = [x for x in lines if x.n < cut], None, {"from": cut, "cut": True}
    heard: HeardVisit = heard or extract.extract(llm, chosen, about)
    rx, marked, worries = build(heard, chosen, last, patient.get("sex", ""), patient.get("name", ""))
    kept = {x.n: x for x in marked}
    everything = [kept.get(x.n) or x.model_copy(update={"left_out": "Next patient" if use != "second" else "Earlier patient"}) for x in lines]
    return rx, everything, worries, {"handover": question, "unclear": [u.model_dump() for u in heard.unclear if u.question.strip()]}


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
    data["patient_worries_shown_separately"] = [w.text for w in worries]
    return json.dumps(data, ensure_ascii=False)


def process(ctx: runner.Context, visit_id: str) -> None:
    started = time.monotonic()
    with transaction() as db:
        visit = db.get(Visit, visit_id)
        if visit is None or visit.state != "working":
            raise runner.StaleJob()
        run, heard = visit.run_no, latest(db, visit_id, "heard")
        said = unpack(heard.payload) if heard else None
        if said and said.get("run") != run:
            said = None
        patient = unpack(db.get(Patient, visit.patient_id).data)
        last, _ = last_signed(db, visit)
        audio = None if said else journal.assemble(db, visit_id)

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
    try:
        rx, lines, worries, open_questions = write(lines, patient, last, said.get("part"))
    except LLMError as exc:
        if exc.code == "BLOCKED":
            raise runner.PermanentError(exc.code) from None
        raise runner.Busy("WRITING_BUSY") from None
    analysis = {"run": run, "lines": [x.model_dump() for x in lines], "worries": [w.model_dump() for w in worries], "draft": rx.model_dump(),
                **open_questions, "findings": [], "second_look": "running", "lost": said.get("lost", 0), "pauses": said.get("pauses", 0), "seconds": said.get("seconds"),
                "listen_s": said.get("took"), "write_s": round(time.monotonic() - wrote, 1), "prompt": extract.PROMPT_VERSION}
    with transaction() as db:
        ctx.guard(db)
        visit = db.get(Visit, visit_id, with_for_update=True)
        if visit.state != "working" or visit.run_no != run:
            raise runner.StaleJob()
        add_revision(db, visit_id, "analysis", analysis)
        visit.page = pack({"rx": rx.model_dump(), "ok": []})
        visit.version += 1
        visit.state, visit.checking, visit.ready_at, visit.error_code = "ready", True, ts(), None

    ctx.step("checking")  # the doctor is already reading while the second model compares
    try:
        analysis["findings"] = [f.model_dump() for f in extract.audit(get_llm("audit"), lines, for_audit(rx, worries))]
        analysis["second_look"] = "done"
    except LLMError as exc:
        log.warning("second look unavailable: %s", exc.code)
        analysis["second_look"] = "unavailable"
    with transaction() as db:
        ctx.guard(db)
        visit = db.get(Visit, visit_id, with_for_update=True)
        if visit.run_no != run:
            raise runner.StaleJob()
        now = unpack(latest(db, visit_id, "analysis").payload)
        analysis["handover"] = now.get("handover")  # the doctor may have answered meanwhile
        add_revision(db, visit_id, "analysis", analysis)
        visit.checking = False

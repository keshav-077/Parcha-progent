"""Everything that changes a visit. Each lookup is limited to the clinic's own records."""
import json
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audio import journal
from app.config import SAMPLE_RATE, get_settings
from app.db.core import add_revision, latest, new_id, pack, unpack
from app.db.models import AudioFrame, Epoch, Event, Job, Patient, Tenant, Visit, ts
from app.jobs import runner
from app.rx import checks, cover
from app.rx.build import DELICATE
from app.rx.extract import Finding
from app.rx.schema import Line, Rx
from app.rx.work import drop_ahead, last_signed

IST = timezone(timedelta(hours=5, minutes=30))
OPEN = ("recording", "paused")
LABELS = {"doctor": "doctor", "dr": "doctor", "clinician": "doctor", "physician": "doctor", "patient": "patient", "pt": "patient", "nurse": "staff", "sister": "staff", "staff": "staff",
          "mother": "attendant", "father": "attendant", "wife": "attendant", "husband": "attendant", "son": "attendant", "daughter": "attendant", "attendant": "attendant", "family": "attendant"}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(code)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def today() -> str:
    return datetime.now(IST).date().isoformat()


def log(db: Session, visit: Visit, kind: str, **data) -> None:
    db.add(Event(tenant_id=visit.tenant_id, visit_id=visit.id, type=kind, data=data))


def load(db: Session, tenant_id: str, visit_id: str, *, lock: bool = False) -> Visit:
    query = select(Visit).where(Visit.id == visit_id, Visit.tenant_id == tenant_id)
    visit = db.scalar(query.with_for_update() if lock else query)
    if visit is None:
        raise ApiError(404, "NOT_FOUND", "This visit was not found.")
    return visit


def patient_of(db: Session, tenant_id: str, patient_id: str) -> Patient:
    patient = db.scalar(select(Patient).where(Patient.id == patient_id, Patient.tenant_id == tenant_id))
    if patient is None:
        raise ApiError(404, "NOT_FOUND", "This patient was not found.")
    return patient


def patients(db: Session, tenant_id: str, query: str) -> list[dict]:
    """Names are encrypted, so matching happens here. Fine for one clinic's list."""
    words, out = query.lower().split(), []
    for p in db.scalars(select(Patient).where(Patient.tenant_id == tenant_id).order_by(Patient.created_at.desc()).limit(5000)):
        data = unpack(p.data)
        if all(w in f"{data['name']} {data.get('phone', '')}".lower() for w in words):
            out.append({"id": p.id, **data})
            if len(out) == 8:
                break
    return out


def new_visit(db: Session, tenant_id: str, patient_id: str) -> Visit:
    patient_of(db, tenant_id, patient_id)
    day = today()
    count = db.scalar(select(func.coalesce(func.max(Visit.token), 0)).where(Visit.tenant_id == tenant_id, Visit.day == day))
    if count >= get_settings().max_visits_per_day:
        raise ApiError(429, "LIMIT", "This clinic has reached today's visit limit.")
    visit = Visit(id=new_id("v"), tenant_id=tenant_id, patient_id=patient_id, day=day, token=count + 1)
    db.add(visit)
    db.flush()
    log(db, visit, "visit.added")
    return visit


def _grant(db: Session, visit: Visit) -> dict:
    for other in db.scalars(select(Visit).where(Visit.tenant_id == visit.tenant_id, Visit.id != visit.id, Visit.state == "recording")):
        pause(db, other, other.current_epoch, None, "another visit started")  # one microphone per clinic
    visit.grant_version += 1
    visit.current_epoch += 1
    epoch = Epoch(visit_id=visit.id, epoch_no=visit.current_epoch, grant_version=visit.grant_version, expires_at=ts() + get_settings().grant_ttl_seconds)
    db.add(epoch)
    db.flush()
    return {"epoch": visit.current_epoch, "grant_version": visit.grant_version}


def start(db: Session, visit: Visit) -> dict:
    """Pressing start records that the patient agreed. Used again to resume after a pause."""
    if visit.state not in ("waiting", "paused", "recording"):
        raise ApiError(409, "STATE", "This visit has already been recorded.")
    _willing(db, visit)
    if visit.state == "recording":  # the page was reloaded: close the old stretch, open a new one
        pause(db, visit, visit.current_epoch, None, "reconnect")
    visit.consent_at = visit.consent_at or ts()
    visit.state, visit.source = "recording", "mic"
    log(db, visit, "recording.on", stretch=visit.current_epoch + 1)
    return _grant(db, visit)


def pause(db: Session, visit: Visit, epoch_no: int, cutoff: int | None, origin: str) -> int | None:
    """Only ever restricts: an earlier cutoff is never widened."""
    if visit.state not in OPEN:
        return None
    visit.state = "paused"
    drop_ahead(db, visit.id)  # it may hold words that are about to be withdrawn
    epoch = journal.get_epoch(db, visit.id, epoch_no) if epoch_no else None
    at = journal.seal_epoch(db, epoch, cutoff) if epoch else None
    log(db, visit, "recording.off", stretch=epoch_no, at=at, by=origin)
    return at


def forget(db: Session, visit: Visit, seconds: int) -> dict:
    """People often say the private thing first and ask afterwards. Destroys the last part of what was recorded."""
    if visit.state != "paused":
        raise ApiError(409, "STATE", "Go private first.")
    left, cuts = seconds * SAMPLE_RATE, {}
    for epoch in db.scalars(select(Epoch).where(Epoch.visit_id == visit.id).order_by(Epoch.epoch_no.desc())):
        end = epoch.cutoff_sample if epoch.cutoff_sample is not None else journal.max_sample(db, visit.id, epoch.epoch_no)
        cuts[epoch.epoch_no] = journal.seal_epoch(db, epoch, max(0, end - left))
        epoch.captured_samples = min(epoch.captured_samples or 0, cuts[epoch.epoch_no])
        left -= end - cuts[epoch.epoch_no]
        if left <= 0:
            break
    gone = seconds - max(0, left) / SAMPLE_RATE
    log(db, visit, "recording.forgotten", seconds=round(gone))
    return {"cuts": cuts, "forgotten": round(gone, 1)}


def aside(db: Session, visit: Visit, epoch_no: int, start: int, end: int) -> None:
    if visit.state in OPEN and 0 <= start < end:
        journal.silence(db, visit.id, epoch_no, start, min(end, start + 150 * SAMPLE_RATE))
        drop_ahead(db, visit.id)


def split(db: Session, visit: Visit, use: str) -> dict | None:
    """The doctor says which part of a recording with two consultations belongs to this patient."""
    data = analysis_of(db, visit)
    found = data.get("handover")
    if visit.state != "ready" or (not found and use != "all"):
        raise ApiError(409, "STATE", "There is nothing to separate here.")
    found = found or {"from": None}
    heard = unpack(latest(db, visit.id, "heard").payload)
    moved = None
    if use == "move":
        rest = [x for x in heard["lines"] if x["n"] >= found["from"]]
        patient = Patient(id=new_id("p"), tenant_id=visit.tenant_id, data=pack({"name": "Walk-in patient", "age": None, "sex": "", "phone": ""}))
        db.add(patient)
        db.flush()
        other = new_visit(db, visit.tenant_id, patient.id)
        began = rest[0].get("start")
        other.source, other.consent_at = visit.source, visit.consent_at
        if began is not None and (pcm := journal.assemble(db, visit.id).pcm[int(began * SAMPLE_RATE) * 2 :]):
            other.current_epoch = other.grant_version = 1
            db.add(Epoch(visit_id=other.id, epoch_no=1, grant_version=1, expires_at=ts(), sealed=True, cutoff_sample=len(pcm) // 2))
            journal.store_pcm(db, other.id, 1, pcm)
        process(db, other)
        lines = [x | {"n": i, "start": None if x.get("start") is None else x["start"] - (began or 0), "end": None if x.get("end") is None else x["end"] - (began or 0)} for i, x in enumerate(rest, 1)]
        add_revision(db, other.id, "heard", heard | {"run": other.run_no, "lines": lines, "part": {"use": "all", "from": None}})
        moved, use = other.id, "first"
    if use == "first" and found.get("cut"):
        add_revision(db, visit.id, "analysis", data | {"handover": found | {"answered": True}})  # the page already holds this part
        visit.version += 1
    else:
        process(db, visit)
        add_revision(db, visit.id, "heard", heard | {"run": visit.run_no, "part": {"use": use, "from": found["from"]}})
    log(db, visit, "recording.separated", use=use, moved=bool(moved))
    return {"moved": moved} if moved else None


def captured(db: Session, visit: Visit, counts: dict[str, int]) -> None:
    for number, samples in counts.items():
        epoch = journal.get_epoch(db, visit.id, int(number)) if str(number).isdigit() else None
        if epoch is not None:
            epoch.captured_samples = max(epoch.captured_samples or 0, max(0, int(samples)))


def finish(db: Session, visit: Visit, final_sample: int | None, counts: dict[str, int] | None = None) -> None:
    if visit.state == "working":
        return
    if visit.state not in OPEN:
        raise ApiError(409, "STATE", "There is no recording to finish.")
    epoch = journal.get_epoch(db, visit.id, visit.current_epoch)
    if epoch is not None:
        journal.seal_epoch(db, epoch, None if epoch.sealed else final_sample)
    captured(db, visit, counts or {})
    process(db, visit)


def process(db: Session, visit: Visit) -> None:
    visit.state, visit.error_code, visit.finished_at = "working", None, visit.finished_at or ts()
    visit.run_no += 1
    runner.enqueue(db, visit, f"run-{visit.run_no}")


def _fresh(visit: Visit) -> None:
    if visit.state != "waiting":
        raise ApiError(409, "STATE", "This visit has already started.")


def _willing(db: Session, visit: Visit) -> None:
    if unpack(db.get(Patient, visit.patient_id).data).get("no_recording"):
        raise ApiError(403, "NOT_WILLING", "This patient does not want to be recorded. Write the prescription by hand.")


def upload(db: Session, visit: Visit, pcm: bytes) -> None:
    _fresh(visit)
    _willing(db, visit)
    visit.consent_at, visit.source = ts(), "upload"
    visit.current_epoch, visit.grant_version = 1, 1
    db.add(Epoch(visit_id=visit.id, epoch_no=1, grant_version=1, expires_at=ts(), sealed=True, cutoff_sample=len(pcm) // 2))
    journal.store_pcm(db, visit.id, 1, pcm)
    log(db, visit, "uploaded", seconds=len(pcm) // 2 // SAMPLE_RATE)
    process(db, visit)


def typed(db: Session, visit: Visit, text: str) -> None:
    _fresh(visit)
    names, lines = {}, []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        label, _, rest = raw.partition(":")
        spoken = rest.strip() if rest.strip() and len(label) <= 24 and not any(c.isdigit() for c in label[-2:]) else raw.strip()
        who = names.setdefault(label.strip().lower(), label.strip()) if spoken != raw.strip() else ""
        lines.append(Line(n=len(lines) + 1, speaker=who, role=LABELS.get(who.lower().rstrip("."), "unknown"), text=spoken))
    if not lines:
        raise ApiError(400, "EMPTY", "There is no text to read.")
    visit.source = "text"
    process(db, visit)
    add_revision(db, visit.id, "heard", {"run": visit.run_no, "lines": [x.model_dump() for x in lines], "model": "typed"})


def by_hand(db: Session, visit: Visit) -> None:
    if visit.state not in ("waiting", "failed", "paused"):
        raise ApiError(409, "STATE", "This visit already has a prescription.")
    last, _ = last_signed(db, visit)
    rx = Rx()
    if last and last.allergies:
        rx.allergies, rx.allergy_status = [a.model_copy(update={"by": "last_visit", "lines": []}) for a in last.allergies], "known"
    visit.state, visit.source, visit.ready_at = "ready", visit.source or "hand", ts()
    visit.page, visit.version = pack({"rx": rx.model_dump(), "ok": []}), visit.version + 1


def analysis_of(db: Session, visit: Visit) -> dict:
    rev = latest(db, visit.id, "analysis")
    data = unpack(rev.payload) if rev else {}
    return data if data.get("run") == visit.run_no else {}


def checks_for(db: Session, visit: Visit, rx: Rx) -> list:
    data = analysis_of(db, visit)
    patient = unpack(db.get(Patient, visit.patient_id).data)
    return checks.run(rx, [Line.model_validate(x) for x in data.get("lines", [])],
                      [Finding.model_validate(x) for x in data.get("findings", [])], patient.get("age"),
                      sex=patient.get("sex", ""), unclear=data.get("unclear"), handover=data.get("handover"), differs=data.get("differs", ""), drafted=json.dumps(data.get("draft", {}), ensure_ascii=False))


def save(db: Session, visit: Visit, version: int, rx: Rx, ok: list[str], seen: list[str] | None = None) -> None:
    """`seen`: additions of the coverage check this window has shown. Others are put in, so neither side loses anything."""
    if visit.state != "ready":
        raise ApiError(409, "STATE", "This prescription is signed. Choose Edit to change it." if visit.state == "signed" else "The prescription is not ready yet.")
    grew = unpack(visit.page).get("grew")
    if version != visit.version and not (grew and version == grew["from"] == visit.version - 1):
        raise ApiError(409, "STALE", "This prescription was changed in another window. It has been reloaded.")
    if grew and seen is not None:
        rx = cover.put(rx, Rx.model_validate(grew["rx"]), set(seen))
    visit.page, visit.version = pack({"rx": rx.model_dump(), "ok": sorted(set(ok))[:200]} | ({"grew": grew} if grew else {})), visit.version + 1


def repeat_last(db: Session, visit: Visit) -> None:
    last, _ = last_signed(db, visit)
    if last is None:
        raise ApiError(404, "NO_LAST", "There is no earlier prescription.")
    page = unpack(visit.page)
    rx = Rx.model_validate(page["rx"])
    have = {(m.generic or m.name).lower() for m in rx.medicines}
    n = 0
    for m in last.medicines:
        if m.action != "stop" and (m.generic or m.name).lower() not in have:
            n += 1
            rx.medicines.append(m.model_copy(update={"id": f"r{visit.version}_{n}", "by": "last_visit", "action": "continue", "lines": [], "heard": ""}))
    save(db, visit, visit.version, rx, page["ok"])


NOTHING = {"NO_AUDIO": "The recording was too short, so the prescription is empty", "NO_SPEECH": "No speech was heard, so the prescription is empty"}


def missing(patient: dict) -> list[str]:
    return [label for label, gone in (("name", patient["name"].startswith("Walk-in")), ("age", patient.get("age") is None), ("sex", not patient.get("sex"))) if gone]


def _on_slip(rx: Rx) -> Rx:
    """What is signed and printed: nothing whose owner is unclear, and no medicine without a name."""
    rx = rx.model_copy(deep=True)
    for part in (*cover.LISTS, "allergies", "medicines"):
        setattr(rx, part, [x for x in getattr(rx, part) if not x.held and (part != "medicines" or x.name.strip())])
    rx.vitals = [v for v in rx.vitals if not v.held]
    if rx.allergy_status == "known" and not rx.allergies:
        rx.allergy_status = "not_asked"
    return rx


def left_out(check, rx: Rx) -> bool:
    """While this is open, something the doctor may have said is not on the signed slip."""
    return check.id.startswith("no_name:") or any(x.held and x.id == check.target for part in (*cover.LISTS, "allergies", "medicines") for x in getattr(rx, part))


def _in_words(check, rx: Rx) -> str:
    """An open question as a statement: it is said once, and signing does not wait for the answer. Others in the room may be listening."""
    kind, item = check.id.split(":")[0], next((x for part in (*cover.LISTS, "allergies", "medicines") for x in getattr(rx, part) if x.id == check.target), None)
    name = (getattr(item, "name", "") or getattr(item, "text", ""))[:60] if item else ""
    if kind == "next_patient":
        return "Another patient may have started to talk in this recording"
    if kind == "wrong_slip":
        return "Most of the talk does not seem to be about this patient"
    if kind == "no_name":
        return "One medicine has no name and will be left out"
    delicate = DELICATE.search(f"{check.message} {name}")
    if getattr(item, "held", False) and name:
        return f"{'One thing' if delicate else name} was not clear and will be left out"
    if delicate:
        return "One open question is on the screen"
    if name and kind in ("strength", "frequency", "duration"):
        return f"{name} has no {({'strength': 'strength', 'frequency': 'timing', 'duration': 'number of days'})[kind]}"
    return check.message.replace("ALLERGY: ", "allergy to ").replace("?", ".").strip(" .")


def before_signing(db: Session, visit: Visit) -> list[dict]:
    """What the doctor should have been told once before signing, the dangers first: [{"id", "text", "danger"}]."""
    if visit.state == "failed":
        return [{"id": "failed", "text": NOTHING.get(visit.error_code or "", "The prescription could not be written, so it is empty"), "danger": False}]
    page = unpack(visit.page)
    rx, out = Rx.model_validate(page["rx"]), []
    for c in checks_for(db, visit, rx):
        if c.level == "must" and (c.id not in page["ok"] or not c.can_confirm):
            out.append({"id": c.id, "text": _in_words(c, rx), "danger": c.id.split(":")[0] in checks.DANGER})
    if is_empty(rx):
        out.append({"id": "empty", "text": "The prescription is empty", "danger": False})
    if gone := missing(unpack(db.get(Patient, visit.patient_id).data)):
        out.append({"id": "details", "text": f"The {', '.join(gone[:-1]) + ' and ' if len(gone) > 1 else ''}{gone[-1]} {'are' if len(gone) > 1 else 'is'} missing", "danger": False})
    return sorted(out, key=lambda p: (not p["danger"], "will be left out" not in p["text"]))


def is_empty(rx: Rx) -> bool:
    return not any((rx.medicines, rx.tests, rx.advice, rx.diagnosis, rx.complaints, rx.follow_up.text))


def warning(points: list[dict]) -> str:
    """All of it in one message: every danger, two of the rest, and how many more there are."""
    danger, rest = [list(dict.fromkeys(p["text"] for p in points if p["danger"] == d)) for d in (True, False)]
    said = [*danger, *rest[:2], *([f"And {len(rest) - 2} more on the screen"] if len(rest) > 2 else [])]
    return ("Careful: " if danger else "") + "".join(f"{t}. " for t in said).strip()


def sign(db: Session, visit: Visit, version: int, told: set[str] | list[str] = ()) -> None:
    """`told`: what the doctor was told and signs in spite of. Anything else that is open is answered with first, once."""
    if visit.state == "signed" and version == visit.version:
        return
    if visit.state not in ("ready", "failed") or version != visit.version:
        raise ApiError(409, "STALE", "The prescription changed. Read it once more, then sign.")
    points = before_signing(db, visit)
    if left := [p for p in points if p["id"] not in told]:
        raise ApiError(409, "CHECKS", warning(left), checks=[p["id"] for p in left])
    if visit.state == "failed":
        by_hand(db, visit)
    page = unpack(visit.page)
    rx = Rx.model_validate(page["rx"])
    found = checks_for(db, visit, rx)
    clinic = unpack(db.get(Tenant, visit.tenant_id).profile)
    rev = add_revision(db, visit.id, "signed", {
        "rx": _on_slip(rx).model_dump(), "clinic": clinic, "confirmed": [c.message for c in found if c.id in page["ok"]],
        "unanswered": [next((c.message for c in found if c.id == p["id"]), p["text"]) for p in points], "signed_at": ts()})
    visit.state, visit.signed_at = "signed", ts()
    log(db, visit, "signed", number=rev.number, hash=rev.content_hash, confirmed=sum(c.id in page["ok"] for c in found), unanswered=sorted({p["id"].split(":")[0] for p in points}))


def remove(db: Session, visit: Visit) -> None:
    db.add(Event(tenant_id=visit.tenant_id, visit_id=visit.id, type="deleted", data={"state": visit.state}))
    patient, others = visit.patient_id, db.scalar(select(func.count()).select_from(Visit).where(Visit.patient_id == visit.patient_id))
    db.delete(visit)
    if others == 1:
        db.flush()
        db.delete(db.get(Patient, patient))


def reopen(db: Session, visit: Visit) -> None:
    if visit.state != "signed":
        raise ApiError(409, "STATE", "This prescription is not signed.")
    visit.state = "ready"
    data = analysis_of(db, visit)
    if late := data.pop("late_rx", None):  # found by the second reading after the signature
        page = unpack(visit.page)
        visit.page = pack(page | {"rx": cover.put(Rx.model_validate(page["rx"]), Rx.model_validate(late)).model_dump()})
        visit.version += 1
        add_revision(db, visit.id, "analysis", data | {"late": 0, "added": data.get("late", 0)})
    log(db, visit, "reopened")


def signed(db: Session, visit: Visit):
    rev = latest(db, visit.id, "signed")
    if visit.state != "signed" or rev is None:
        raise ApiError(409, "UNSIGNED", "Sign the prescription first.")
    return rev, unpack(rev.payload)


def _ids(rx: Rx) -> list[str]:
    out = [x.id for part in (*cover.LISTS, "allergies", "medicines") for x in getattr(rx, part)] + [f"vital:{v.name}" for v in rx.vitals]
    return [*out, *(["follow_up"] if rx.follow_up.text else []), *(["allergy_status"] if rx.allergy_status == "none" else [])]


def row(db: Session, visit: Visit) -> dict:
    return {"id": visit.id, "token": visit.token, "state": visit.state, "patient": {"id": visit.patient_id, **unpack(db.get(Patient, visit.patient_id).data)},
            "finished_at": visit.finished_at, "ready_at": visit.ready_at, "signed_at": visit.signed_at, "created_at": visit.created_at}


def view(db: Session, visit: Visit) -> dict:
    out = row(db, visit) | {"error": visit.error_code, "version": visit.version, "checking": visit.checking, "source": visit.source,
                            "epoch": visit.current_epoch, "rx": None, "ok": [], "checks": [], "lines": [], "worries": [], "last": None, "step": None}
    if visit.state == "working":
        job = db.scalar(select(Job).where(Job.visit_id == visit.id).order_by(Job.created_at.desc()).limit(1))
        out["step"] = job.step if job else None
    last, when = last_signed(db, visit)
    if last:
        out["last"] = {"date": datetime.fromtimestamp(when, UTC).astimezone(IST).date().isoformat(), "rx": last.model_dump()}
    if visit.page and visit.state in ("ready", "signed"):
        page = unpack(visit.page)
        out["grew"] = _ids(Rx.model_validate(page["grew"]["rx"])) if page.get("grew") else []
        rx, data = Rx.model_validate(page["rx"]), analysis_of(db, visit)
        out |= {"rx": rx.model_dump(), "ok": page["ok"], "checks": [c.model_dump() for c in checks_for(db, visit, rx)], "worries": data.get("worries", []),
                "second_look": data.get("second_look"), "filled": data.get("filled", []), "added": data.get("added", 0), "late": data.get("late", 0), "two_patients": bool(data.get("handover")) and not data["handover"].get("answered"), "lost": data.get("lost", 0), "pauses": data.get("pauses", 0)}
        out["lines"] = data.get("lines", [])
        out["has_audio"] = db.scalar(select(func.count()).select_from(AudioFrame).where(AudioFrame.visit_id == visit.id)) > 0
        rev = latest(db, visit.id, "signed")
        out["signed_number"] = rev.number if rev else 0
        if visit.state == "signed" and rev:
            out["rx"] = unpack(rev.payload)["rx"]  # as signed: without what was left out
    return out

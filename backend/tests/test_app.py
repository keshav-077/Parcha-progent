import hashlib
import io
import json
import struct
import wave

import numpy as np
import pytest
from app.audio import journal
from app.db import core
from app.db.core import transaction
from app.db.models import AudioFrame, Event, Patient, Revision, Tenant, Visit
from app.jobs import runner
from app.main import app
from app.providers import llm, speech
from app.providers.llm import LLMError
from app.providers.speech import SpeechUnavailable
from app.rx import work
from conftest import Doctor, Writer, drain, hears
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from starlette.websockets import WebSocketDisconnect

SECOND = 16_000
TEXT = "Patient: fever for 3 days, penicillin allergy\nDoctor: Dolo 650 three times a day for 3 days"
FEVER = {"speakers": [{"id": "A", "role": "patient"}, {"id": "Patient", "role": "patient"}, {"id": "Doctor", "role": "doctor"}, {"id": "B", "role": "doctor"}], "patient_language": "te",
         "complaints": [{"text": "Fever", "since": "3 days", "lines": [1]}], "allergies": [{"to": "Penicillin", "lines": [1]}], "diagnosis": [{"text": "Viral fever", "certainty": "definite", "lines": [2]}],
         "medicines": [{"name": "Dolo", "strength": "650", "frequency": "TDS", "duration": "3 days", "food": "after", "lines": [2]}]}


def wav(seconds):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SECOND)
        w.writeframes((np.sin(np.arange(int(seconds * SECOND)) / 12) * 8000).astype("<i2").tobytes())
    return out.getvalue()


def frame(grant, seq, samples=SECOND // 10):
    pcm = np.full(samples, 900, "<i2").tobytes()
    head = json.dumps({**grant, "seq": seq, "start_sample": seq * samples, "sample_count": samples, "checksum": hashlib.sha256(pcm).hexdigest()}).encode()
    return struct.pack("<I", len(head)) + head + pcm


def send(ws, data):
    ws.send_bytes(data)
    while (m := ws.receive_json())["type"] in ("live_off", "text"):
        pass
    return m


def stored():
    with transaction() as db:
        return db.scalar(select(func.coalesce(func.sum(AudioFrame.sample_count), 0)))


def test_typed_visit_to_signed_copy_and_exports(doctor):
    doctor.ok("PUT", "/v1/me", json={"doctor": "Dr. Rao", "reg_no": "TS1"})
    v = doctor.typed(Writer(extract=FEVER, translate=[""]), TEXT)
    assert v["state"] == "ready" and v["second_look"] == "done" and v["checks"] == []
    v = doctor.sign(v)
    assert v["state"] == "signed" and v["signed_number"] == 1
    copy = doctor.ok("GET", f"/v1/visits/{v['id']}/copy?lang=te")
    assert "ఉదయం 1" in copy["message"] and "Dr. Rao" in copy["message"]
    assert doctor.ok("GET", f"/v1/visits/{v['id']}/note")["text"].startswith("S: Fever × 3 days")
    kinds = [e["resource"]["resourceType"] for e in doctor.ok("GET", f"/v1/visits/{v['id']}/fhir")["entry"]]
    assert kinds[0] == "Composition" and {"Patient", "MedicationRequest", "AllergyIntolerance"} <= set(kinds)


def test_the_server_refuses_to_sign_over_an_open_allergy(doctor):
    heard = FEVER | {"medicines": [{"name": "Augmentin", "strength": "625", "frequency": "BD", "duration": "5 days", "lines": [2]}]}
    v = doctor.typed(Writer(extract=heard), "Patient: penicillin allergy\nDoctor: Augmentin 625 twice a day for 5 days")
    r = doctor.http.post(f"/v1/visits/{v['id']}/sign", json={"version": v["version"]})
    assert r.status_code == 409 and r.json()["code"] == "CHECKS"
    signed = doctor.sign(v)  # the doctor confirmed each check: allowed, and recorded
    with transaction() as db:
        assert db.scalar(select(Event).where(Event.visit_id == signed["id"], Event.type == "signed")).data["confirmed"] >= 1


def test_an_edit_in_a_second_window_is_not_overwritten(doctor):
    v = doctor.typed(Writer(extract=FEVER), TEXT)
    assert doctor.save(v, tests=[{"id": "x", "text": "CBC", "by": "doctor"}]).status_code == 200
    assert doctor.save(v, tests=[]).json()["code"] == "STALE"
    assert doctor.http.post(f"/v1/visits/{v['id']}/sign", json={"version": v["version"]}).json()["code"] == "STALE"


def test_correcting_a_signed_prescription_keeps_the_first(doctor):
    v = doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT))
    assert doctor.save(v).status_code == 409
    v = doctor.ok("POST", f"/v1/visits/{v['id']}/reopen")
    v["rx"]["medicines"][0]["duration"] = "5 days"
    assert doctor.sign(v)["signed_number"] == 2
    with transaction() as db:
        assert db.scalar(select(func.count()).select_from(Revision).where(Revision.kind == "signed")) == 2


def test_the_next_visit_remembers_allergies_and_can_repeat_medicines(doctor):
    first = doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT))
    llm.set_llm(Writer(extract={"complaints": [{"text": "Cough", "lines": [1]}]}))
    v = doctor.ok("POST", "/v1/visits", json={"patient_id": first["patient"]["id"]})
    assert v["last"]["rx"]["medicines"][0]["name"] == "Dolo"
    doctor.ok("POST", f"/v1/visits/{v['id']}/text", json={"text": "Patient: cough"})
    drain()
    v = doctor.see(v["id"])
    assert [a["text"] for a in v["rx"]["allergies"]] == ["Penicillin"] and v["rx"]["allergies"][0]["by"] == "last_visit"
    v = doctor.ok("POST", f"/v1/visits/{v['id']}/repeat-last")
    assert [(m["name"], m["action"], m["by"]) for m in v["rx"]["medicines"]] == [("Dolo", "continue", "last_visit")]


def test_say_what_to_change(doctor):
    v = doctor.typed(Writer(extract=FEVER, amend={"changes": [
        {"op": "update", "section": "medicines", "id": "m4", "medicine": {"name": "", "frequency": "BD"}},
        {"op": "add", "section": "medicines", "medicine": {"name": "Pan 40", "frequency": "OD", "morning": 1, "food": "before", "duration": "5 days"}}]}), TEXT)
    mid = v["rx"]["medicines"][0]["id"]
    llm._override.answers["amend"]["changes"][0]["id"] = mid
    v = doctor.ok("POST", f"/v1/visits/{v['id']}/say", json={"text": "Dolo twice a day, add Pan 40 in the morning before food for 5 days"})
    a, b = v["rx"]["medicines"]
    assert (a["name"], a["strength"], a["pattern"], a["duration"], a["by"]) == ("Dolo", "650 mg", "1-0-1", "3 days", "doctor")
    assert (b["name"], b["strength"], b["pattern"], b["food"]) == ("Pan", "40 mg", "1-0-0", "before") and v["changed"] == 2


def test_uploaded_recording_and_replay(doctor):
    hears(("A", "fever for 3 days, penicillin allergy"), ("B", "Dolo 650 three times a day for 3 days"))
    llm.set_llm(Writer(extract=FEVER))
    v = doctor.patient()
    doctor.ok("POST", f"/v1/visits/{v['id']}/upload", files={"file": ("a.wav", wav(4), "audio/wav")})
    drain()
    v = doctor.see(v["id"])
    assert v["state"] == "ready" and v["has_audio"] and v["lines"][1]["role"] == "doctor"
    assert doctor.http.get(f"/v1/visits/{v['id']}/audio?start=0&end=1").content[:4] == b"RIFF"
    other = doctor.patient()
    assert doctor.http.post(f"/v1/visits/{other['id']}/upload", files={"file": ("a.wav", b"nonsense", "audio/wav")}).status_code == 400


def test_a_writing_outage_keeps_the_words_and_retry_does_not_listen_again(doctor, monkeypatch):
    calls = hears(("A", "fever"), ("B", "Dolo 650"))
    monkeypatch.setattr(runner, "BUSY_WAITS", [])
    llm.set_llm(Writer(down=["extract"]))
    v = doctor.patient()
    doctor.ok("POST", f"/v1/visits/{v['id']}/upload", files={"file": ("a.wav", wav(3), "audio/wav")})
    drain()
    assert doctor.see(v["id"])["state"] == "failed"
    llm.set_llm(Writer(extract=FEVER))
    doctor.ok("POST", f"/v1/visits/{v['id']}/retry")
    drain()
    assert doctor.see(v["id"])["state"] == "ready" and len(calls) == 1


def test_a_speech_outage_and_silence_are_said_plainly(doctor, monkeypatch):
    monkeypatch.setattr(runner, "BUSY_WAITS", [])

    def down(pcm, parts):
        raise SpeechUnavailable("x")

    for transcriber, code in ((down, "SPEECH_BUSY"), (lambda p, q: ([], "m"), "NO_SPEECH")):
        speech.set_transcriber(transcriber)
        v = doctor.patient()
        doctor.ok("POST", f"/v1/visits/{v['id']}/upload", files={"file": ("a.wav", wav(2), "audio/wav")})
        drain()
        v = doctor.see(v["id"])
        assert (v["state"], v["error"], v["rx"]) == ("failed", code, None)
        assert doctor.ok("POST", f"/v1/visits/{v['id']}/by-hand")["state"] == "ready"


def test_a_missing_second_check_is_shown(doctor):
    v = doctor.typed(Writer(extract=FEVER, down=["audit"]), TEXT)
    assert v["state"] == "ready" and v["second_look"] == "unavailable" and not v["checking"]


def test_off_the_record_means_nothing_is_kept(doctor):
    v = doctor.patient()
    grant = doctor.ok("POST", f"/v1/visits/{v['id']}/start")["grant"]
    with doctor.http.websocket_connect(f"/v1/visits/{v['id']}/audio-stream") as ws:
        for n in range(5):
            assert send(ws, frame(grant, n))["type"] == "saved"
        assert doctor.ok("POST", f"/v1/visits/{v['id']}/pause", json={"epoch": 1, "cutoff_sample": 5000})["cutoff"] == 5000
        assert stored() == 5000 and send(ws, frame(grant, 5))["code"] == "AFTER_CUTOFF"
        fresh = doctor.ok("POST", f"/v1/visits/{v['id']}/start")["grant"]
        assert send(ws, frame(grant, 9))["code"] == "AFTER_CUTOFF" and send(ws, frame(fresh, 0))["type"] == "saved"
    assert stored() == 6600


def test_only_one_visit_records_at_a_time(doctor):
    a, b = doctor.patient("A"), doctor.patient("B")
    doctor.ok("POST", f"/v1/visits/{a['id']}/start")
    doctor.ok("POST", f"/v1/visits/{b['id']}/start")
    assert (doctor.see(a["id"])["state"], doctor.see(b["id"])["state"]) == ("paused", "recording")


def test_another_clinic_sees_nothing(doctor):
    v = doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT))
    other, vid = Doctor(), v["id"]
    for method, path, body in [("GET", "", None), ("GET", "/copy", None), ("GET", "/fhir", None), ("GET", "/note", None), ("GET", "/audio?start=0&end=1", None), ("POST", "/reopen", None),
                               ("POST", "/start", None), ("POST", "/sign", {"version": 1}), ("DELETE", "", None)]:
        assert other.http.request(method, f"/v1/visits/{vid}{path}", json=body).status_code == 404, path
    assert other.http.post("/v1/visits", json={"patient_id": v["patient"]["id"]}).status_code == 404
    assert other.ok("GET", "/v1/patients?q=asha") == [] and other.ok("GET", "/v1/day")["visits"] == []
    with pytest.raises(WebSocketDisconnect), other.http.websocket_connect(f"/v1/visits/{vid}/audio-stream") as ws:
        ws.receive_json()


def test_requests_need_the_app_header_and_a_genuine_cookie(doctor):
    assert doctor.http.post("/v1/logout", headers={"x-parcha": ""}).status_code == 403
    doctor.http.cookies.set("parcha", "clinic_other.0000")
    assert doctor.http.get("/v1/day", headers={"cookie": "parcha=clinic_x.00"}).status_code == 401


def test_login_opens_the_same_clinic_elsewhere(doctor):
    doctor.patient("Ravi")
    doctor.ok("POST", "/v1/account", json={"email": "Dr@Clinic.in", "password": "longenough"})
    other = Doctor()
    assert other.http.post("/v1/login", json={"email": "dr@clinic.in", "password": "wrong-one"}).status_code == 401
    other.ok("POST", "/v1/login", json={"email": "dr@clinic.in", "password": "longenough"})
    assert other.ok("GET", "/v1/day")["visits"][0]["patient"]["name"] == "Ravi"
    for _ in range(8):
        last = other.http.post("/v1/login", json={"email": "dr@clinic.in", "password": "nope"})
    assert last.status_code == 429


def signup(http, **kw):
    return http.post("/v1/signup", json={"name": "Dr. Asha", "email": "asha@clinic.in", "password": "longenough"} | kw)


def test_signing_up_makes_a_clinic_with_the_doctors_name(doctor):
    http = TestClient(app, headers={"x-parcha": "1"})
    assert http.get("/v1/me").status_code == 401
    me = signup(http, name="  Dr.  Asha ")
    assert me.status_code == 200 and me.json()["profile"]["doctor"] == "Dr. Asha" and me.json()["email"] == "asha@clinic.in" and not me.json()["toured"]
    assert http.get("/v1/day").json()["visits"] == []
    http.post("/v1/logout")
    assert http.get("/v1/me").status_code == 401
    assert http.post("/v1/login", json={"email": "Asha@clinic.in", "password": "longenough"}).json()["profile"]["doctor"] == "Dr. Asha"


def test_a_refused_signup_leaves_nothing_behind(doctor):
    http = TestClient(app, headers={"x-parcha": "1"})
    assert signup(TestClient(app, headers={"x-parcha": "1"})).status_code == 200
    with transaction() as db:
        before = db.scalar(select(func.count()).select_from(Tenant))
    taken = signup(http, email="ASHA@clinic.in", password="another-one")
    assert taken.status_code == 409 and "Sign in" in taken.json()["message"] and "parcha" not in http.cookies
    assert signup(http, email="b@clinic.in", password="short").status_code == 400
    assert signup(http, email="not-an-email").status_code == 400
    assert signup(http, email="b@clinic.in", name="  ").status_code == 400
    assert http.post("/v1/signup", headers={"x-parcha": ""}, json={"name": "A", "email": "c@d.in", "password": "longenough"}).status_code == 403
    with transaction() as db:
        assert db.scalar(select(func.count()).select_from(Tenant)) == before
    assert http.get("/v1/me").status_code == 401


def test_the_tour_starts_once_for_each_clinic(doctor):
    http = TestClient(app, headers={"x-parcha": "1"})
    signup(http)
    assert http.post("/v1/toured").status_code == 200 and http.post("/v1/toured").status_code == 200
    assert http.get("/v1/me").json()["toured"]
    with transaction() as db:
        assert db.scalar(select(func.count()).select_from(Event).where(Event.type == "toured")) == 1
    elsewhere = TestClient(app, headers={"x-parcha": "1"})
    assert elsewhere.post("/v1/login", json={"email": "asha@clinic.in", "password": "longenough"}).json()["toured"]
    assert not doctor.ok("GET", "/v1/me")["toured"]  # another clinic still gets it
    doctor.patient()
    assert doctor.ok("GET", "/v1/me")["toured"]  # already at work: do not interrupt


def test_names_and_words_are_encrypted_and_deletable(doctor):
    v = doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT, name="Savitri"))
    with transaction() as db:
        blobs = [p.data for p in db.scalars(select(Patient))] + [r.payload for r in db.scalars(select(Revision))] + [x.page for x in db.scalars(select(Visit))]
        assert not any(b"Savitri" in b or b"Dolo" in b for b in blobs)
        assert "Savitri" not in json.dumps([e.data for e in db.scalars(select(Event))])
    doctor.ok("DELETE", f"/v1/visits/{v['id']}")
    with transaction() as db:
        assert db.scalar(select(func.count()).select_from(Revision)) == 0 and db.scalar(select(func.count()).select_from(Patient)) == 0


def test_the_register_is_safe_to_open_in_excel(doctor):
    doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT, name="=HYPERLINK(1)"))
    text = doctor.http.get("/v1/day.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text and "Dolo 650 mg 1-1-1 3 days" in text


def test_a_slow_worker_cannot_publish_over_a_newer_run(doctor):
    llm.set_llm(Writer(extract=FEVER))
    v = doctor.patient()
    doctor.ok("POST", f"/v1/visits/{v['id']}/text", json={"text": TEXT})
    job, vid = runner.claim("first")
    with pytest.raises(runner.StaleJob):
        work.process(runner.Context(job, "someone-else"), vid)
    assert doctor.see(vid)["rx"] is None


TWO_VISITS = "Doctor: Dolo 650 thrice a day, come after 3 days\nPatient: Thank you doctor\nDoctor: Next. Come in, sit. What happened?\nNew: I have sugar, my feet are numb"


class Splitter(Writer):
    """Says the second consultation starts at line 3, and writes whatever part it is given."""

    def run(self, task, system, user, schema):
        if task == "handover":
            self.calls.append((task, user))
            return schema(next_from=3)
        if task == "extract":
            first = "Dolo 650" in user
            self.answers["extract"] = {"speakers": [{"id": "Doctor", "role": "doctor"}], "complaints": [{"text": "Fever" if first else "Numb feet", "lines": [1 if first else 4]}]}
        return super().run(task, system, user, schema)


def test_the_next_patient_in_the_same_recording(doctor):
    v = doctor.typed(Splitter(), TWO_VISITS)
    assert [c["text"] for c in v["rx"]["complaints"]] == ["Fever"] and v["two_patients"]
    ask = next(c for c in v["checks"] if c["id"].startswith("next_patient"))
    assert not ask["can_confirm"]
    saved = doctor.ok("PUT", f"/v1/visits/{v['id']}/rx", json={"version": v["version"], "rx": v["rx"], "ok": [c["id"] for c in v["checks"]]})
    assert doctor.http.post(f"/v1/visits/{v['id']}/sign", json={"version": saved["version"]}).json()["code"] == "CHECKS"  # ticking it off is not enough
    out = doctor.ok("POST", f"/v1/visits/{v['id']}/split", json={"use": "move"})
    drain()
    a, b = doctor.see(v["id"]), doctor.see(out["moved"])
    assert not a["two_patients"] and [c["text"] for c in a["rx"]["complaints"]] == ["Fever"]
    assert [x["text"][:4] for x in b["lines"]] == ["Next", "I ha"] and b["patient"]["id"] != a["patient"]["id"]


def test_the_doctor_can_say_the_second_part_is_this_patient(doctor):
    v = doctor.typed(Splitter(), TWO_VISITS)
    doctor.ok("POST", f"/v1/visits/{v['id']}/split", json={"use": "second"})
    drain()
    v = doctor.see(v["id"])
    assert [c["text"] for c in v["rx"]["complaints"]] == ["Numb feet"] and not v["two_patients"]


def test_audio_the_device_recorded_but_never_sent_is_reported(doctor):
    hears(("A", "fever"))
    llm.set_llm(Writer(extract=FEVER))
    v = doctor.patient()
    grant = doctor.ok("POST", f"/v1/visits/{v['id']}/start")["grant"]
    with doctor.http.websocket_connect(f"/v1/visits/{v['id']}/audio-stream") as ws:
        for n in range(20):
            send(ws, frame(grant, n))
    doctor.ok("POST", f"/v1/visits/{v['id']}/finish", json={"final_sample": None, "captured": {"1": 5 * SECOND}})
    drain()
    assert doctor.see(v["id"])["lost"] == 3.0


def test_a_busy_service_is_waited_for(doctor, monkeypatch):
    monkeypatch.setattr(runner, "BUSY_WAITS", [0, 0, 0])
    w = Writer(extract=FEVER, down=["extract"])
    llm.set_llm(w)
    v = doctor.patient()
    doctor.ok("POST", f"/v1/visits/{v['id']}/text", json={"text": TEXT})
    assert runner.run_one(work.process, "w") and doctor.see(v["id"])["step"] == "busy"
    w.down.clear()
    drain()
    assert doctor.see(v["id"])["state"] == "ready"


def test_removing_something_is_not_questioned_again(doctor):
    heard = FEVER | {"vitals": [{"name": "Sugar", "value": "380", "lines": [1]}]}
    v = doctor.typed(Writer(extract=heard), "Patient: fever for 3 days, penicillin allergy, sugar is 380\nDoctor: Dolo 650 mg three times a day for 3 days")
    r = doctor.save(v, vitals=[], medicines=[]).json()
    assert not [c for c in r["checks"] if c["id"].startswith("lost")]


def test_an_older_database_is_upgraded_and_keeps_its_records(doctor):
    from app.db import core
    v = doctor.sign(doctor.typed(Writer(extract=FEVER), TEXT))
    with core.get_engine().begin() as conn:
        conn.exec_driver_sql("ALTER TABLE epochs DROP COLUMN captured_samples")
    core.init_db()
    assert doctor.see(v["id"])["rx"]["medicines"][0]["name"] == "Dolo"
    assert doctor.ok("POST", f"/v1/visits/{doctor.patient()['id']}/start")["grant"]["epoch"] == 1


# ---- coverage check, spoken details, the page written ahead, and "Hey Scribe" ----------------

TALK = "Doctor: Your name and age?\nPatient: My name is Ravi Kumar, 45, male\nDoctor: Do you smoke?\nPatient: Yes, ten a day\nDoctor: Take Dolo 650 twice a day for 3 days"
DOLO = {"name": "Dolo", "strength": "650", "frequency": "BD", "duration": "3 days", "lines": [5]}
TALKERS = [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}]


def heard_talk(**kw):
    return Writer(extract={"speakers": TALKERS, "medicines": [DOLO], "patient": {"name": "Ravi Kumar", "age": 45, "sex": "M", "lines": [2]}},
                  nodes=[{"text": "Smokes ten a day", "lines": [3, 4]}], add={"habits": [{"text": "Smokes 10 a day", "lines": [3, 4]}]}, **kw)


def test_a_slip_without_a_name_is_filled_from_the_talk_and_missed_facts_are_added(doctor):
    writer = heard_talk()
    v = doctor.typed(writer, TALK, name="Walk-in patient", age=None, sex="")
    assert (v["patient"]["name"], v["patient"]["age"], v["patient"]["sex"]) == ("Ravi Kumar", 45, "M") and v["filled"] == ["age", "name", "sex"]
    assert [h["text"] for h in v["rx"]["history"]] == ["Smokes 10 a day"] and v["added"] == 1 and v["checks"] and all(c["level"] == "look" for c in v["checks"])
    assert "Smokes ten a day (lines 3, 4)" in next(u for t, u in writer.calls if t == "audit")


def test_typed_details_win_and_a_wrong_slip_is_asked_about(doctor):
    v = doctor.typed(heard_talk(), TALK, name="Asha", age=8, sex="F")
    assert v["patient"]["name"] == "Asha" and any(c["id"].startswith("differs:") and c["level"] == "must" for c in v["checks"])


def test_an_edit_made_while_the_coverage_check_runs_loses_nothing(doctor):
    v = doctor.typed(heard_talk(), TALK)
    mine = v["rx"] | {"history": [], "advice": [{"id": "n1", "text": "Rest", "by": "doctor"}]}  # this window has not seen the addition
    after = doctor.ok("PUT", f"/v1/visits/{v['id']}/rx", json={"version": v["version"] - 1, "rx": mine, "ok": [], "seen": []})
    assert [h["text"] for h in after["rx"]["history"]] == ["Smokes 10 a day"] and after["rx"]["advice"][0]["text"] == "Rest"
    gone = doctor.ok("PUT", f"/v1/visits/{v['id']}/rx", json={"version": after["version"], "rx": after["rx"] | {"history": []}, "ok": [], "seen": after["grew"]})
    assert gone["rx"]["history"] == []  # removed by the doctor, so it stays removed


def test_no_concept_list_still_gives_a_second_look(doctor):
    v = doctor.typed(heard_talk(down=("nodes",)), TALK)
    assert v["second_look"] == "done" and v["added"] == 1


def voice(seconds, loud=True):
    x = np.random.default_rng(0).normal(0, 3000 if loud else 5, int(seconds * 16000))
    return x.astype("<i2").tobytes()


def record(doctor, visit, pcm):
    grant = doctor.ok("POST", f"/v1/visits/{visit}/start")["grant"]
    with core.transaction() as db:
        journal.store_pcm(db, visit, grant["epoch"], pcm)
    return grant


def test_the_page_written_ahead_is_used_only_if_nothing_was_said_since(doctor):
    llm.set_llm(heard_talk())
    calls = hears(("Doctor", "Your name and age?"), ("Patient", "My name is Ravi Kumar, 45, male"), ("Doctor", "Do you smoke?"), ("Patient", "Yes, ten a day"), ("Doctor", "Take Dolo 650 twice a day for 3 days"))
    for tail, times in ((voice(3, loud=False), 1), (voice(3), 2)):
        calls.clear()
        v = doctor.patient()["id"]
        grant = record(doctor, v, voice(24))
        ahead = doctor.ok("POST", f"/v1/visits/{v}/ahead")["ahead"]
        assert ahead["rx"]["medicines"][0]["name"] == "Dolo" and doctor.see(v)["state"] == "recording"
        with core.transaction() as db:
            db.add(AudioFrame(visit_id=v, epoch_no=grant["epoch"], seq=900, start_sample=24 * 16000, sample_count=len(tail) // 2, checksum="x", data=core.seal(tail)))
        doctor.ok("POST", f"/v1/visits/{v}/finish", json={"final_sample": 27 * 16000})
        drain()
        assert doctor.see(v)["state"] == "ready" and len(calls) == times


def test_going_private_throws_the_page_written_ahead_away(doctor):
    llm.set_llm(heard_talk())
    hears(("Doctor", "Take Dolo 650 twice a day for 3 days"))
    v = doctor.patient()["id"]
    grant = record(doctor, v, voice(24))
    assert doctor.ok("POST", f"/v1/visits/{v}/ahead")["ahead"]
    doctor.ok("POST", f"/v1/visits/{v}/pause", json={"epoch": grant["epoch"], "cutoff_sample": 10 * 16000})
    with core.transaction() as db:
        assert core.latest(db, v, "ahead") is None
    assert doctor.ok("POST", f"/v1/visits/{v}/ahead")["ahead"] is None


def test_what_is_found_after_signing_is_offered_and_added_on_reopening(doctor):
    llm.set_llm(heard_talk())
    v = doctor.patient(name="Ravi Kumar", age=45, sex="M")
    doctor.ok("POST", f"/v1/visits/{v['id']}/text", json={"text": TALK})

    class SignsAtOnce(Writer):
        def run(self, task, system, user, schema):
            if task == "audit":  # the doctor signs while the second reading is still at work
                doctor.sign(doctor.see(v["id"]))
            return super().run(task, system, user, schema)
    llm.set_llm(SignsAtOnce(extract=heard_talk().answers["extract"], add={"habits": [{"text": "Smokes 10 a day", "lines": [3, 4]}]}))
    drain()
    signed = doctor.see(v["id"])
    assert signed["state"] == "signed" and signed["late"] == 1 and signed["rx"]["history"] == []
    again = doctor.ok("POST", f"/v1/visits/{v['id']}/reopen")
    assert [h["text"] for h in again["rx"]["history"]] == ["Smokes 10 a day"] and again["late"] == 0


def test_the_second_reading_tries_again_when_the_service_was_busy(doctor):
    class BusyOnce(Writer):
        def run(self, task, system, user, schema):
            if task == "audit" and not any(t == "audit" for t, _ in self.calls):
                self.calls.append((task, user))
                raise LLMError("QUOTA", task)
            return super().run(task, system, user, schema)
    v = doctor.typed(BusyOnce(extract=heard_talk().answers["extract"], add={"habits": [{"text": "Smokes 10 a day", "lines": [3, 4]}]}), TALK)
    assert v["second_look"] == "done" and v["added"] == 1 and {x["role"] for x in v["lines"]} == {"doctor", "patient"}


@pytest.mark.parametrize(("new", "asks"), [("Hello,", False), ("Hello doctor, my feet are numb", True)])
def test_only_calling_the_next_patient_leaves_nothing_to_ask(doctor, new, asks):
    v = doctor.typed(Splitter(), f"Doctor: Dolo 650 thrice a day\nPatient: Thank you doctor\nDoctor: Next patient, please.\nNew: {new}")
    assert [c["text"] for c in v["rx"]["complaints"]] == ["Fever"] and [x["left_out"] for x in v["lines"]][2:] == ["Next patient"] * 2
    assert any(c["id"].startswith("next_patient") for c in v["checks"]) is asks

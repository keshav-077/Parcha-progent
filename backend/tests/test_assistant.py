"""What Scribe may and may not do, whatever the voice model asks for."""
import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from app.api import talk, visits
from app.audio import assistant, journal
from app.audio.assistant import Desk
from app.db import core
from app.db.models import AudioFrame, Tenant
from app.main import app
from app.providers import agent, llm
from conftest import Writer
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

DOLO = {"name": "Dolo", "strength": "650", "frequency": "BD", "duration": "3 days", "food": "after", "lines": [1]}
TELMA = {"name": "Telma", "frequency": "OD", "morning": 1, "duration": "1 month", "lines": [1]}
SAID = "Doctor: Take Dolo 650 twice a day after food for 3 days and Telma every morning for 1 month\nPatient: no allergies"


def visit(doctor, *medicines, who=None, text=SAID, **writer):
    speakers = [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}]
    return doctor.typed(Writer(extract={"speakers": speakers, "medicines": list(medicines), "no_allergies": {"lines": [2]}}, **writer), text, **(who or {"name": "Walk-in patient", "age": None, "sex": ""}))


def desk(v=None, heard="", **kw):
    with core.transaction() as db:
        tenant = db.scalar(select(Tenant.id))
    return Desk(tenant, visit=v["id"] if v else "", heard=heard, everything=heard, **kw)


def ask(d, action, heard=None, /, **args):
    if heard is not None:
        d.heard, d.everything = heard, f"{d.everything} {heard}"
    d.actions = 0
    return assistant.request(d, action, args)


RAVI = {"name": "Ravi", "age": 45, "sex": "M"}


# ---- starting and moving about -----------------------------------------------------------------


def test_start_needs_no_details_and_takes_only_those_that_were_said(doctor):
    assert ask(desk(), "start_visit", "start without patient info") == {"screen": {"action": "start", "patient": {}}}
    r = ask(desk(), "next_patient", "next patient Ravi Kumar", name="Ravi Kumar", age=45, sex="M")
    assert r["screen"] == {"action": "next", "patient": {"name": "Ravi Kumar"}} and r["unheard"] == ["age", "sex"]


@pytest.mark.parametrize("name", ["finish_visit", "go_private", "forget_last_minute", "sign", "read_back", "print_prescription", "change_prescription", "set_patient", "answer_question", "repeat_last_medicines"])
def test_actions_without_a_patient_or_recording_are_refused(doctor, name):
    assert ask(desk(), name, "yes do it")["done"] is False


def test_an_action_that_does_not_exist_and_too_many_at_once_are_refused(doctor):
    d = desk()
    assert ask(d, "delete_everything", "delete all")["done"] is False
    d.actions = assistant.MAX_ACTIONS
    assert "Too many" in assistant.request(d, "look_up", {"what": "today"})["why"]


def test_another_clinics_patient_cannot_be_reached(doctor):
    mine = visit(doctor, DOLO)
    with pytest.raises(visits.ApiError):
        assistant.request(Desk("somebody-else", visit=mine["id"]), "read_back", {})


def test_opening_a_patient_by_name_asks_when_two_match(doctor):
    doctor.patient(name="Lakshmi Devi")
    doctor.patient(name="Lakshmi Rao")
    v = doctor.patient(name="Suresh")
    assert "Several match" in ask(desk(), "open_patient", "open Lakshmi", name="Lakshmi")["why"]
    assert ask(desk(), "open_patient", "open Suresh", name="Suresh")["screen"]["visit"] == v["id"]
    assert ask(desk(recording=True), "open_patient", "open Suresh", name="Suresh")["done"] is False


# ---- what is asked after the visit ----------------------------------------------------------------


def test_missing_details_are_asked_first_then_the_open_question_then_reading_back(doctor):
    v = visit(doctor, DOLO, TELMA)
    d = desk(v)
    ready, message = assistant.review(d)
    assert ready and "name, age and sex" in message
    r = ask(d, "set_patient", "Ravi, 45, male", **RAVI)
    assert r["saved"] == {"name": "Ravi", "age": 45, "sex": "M"} and "Telma" in r["next"] and "strength" in r["next"]
    llm.set_llm(Writer(amend={"changes": [{"op": "update", "section": "medicines", "id": next(m["id"] for m in v["rx"]["medicines"] if m["name"] == "Telma"), "medicine": {"name": "", "strength": "40"}}]}))
    r = ask(d, "answer_question", "forty", answer="40")
    assert r["done"] and r["next"] == "Call read_back."
    assert doctor.see(v["id"])["patient"]["name"] == "Ravi"


def test_a_detail_nobody_said_is_not_saved_and_is_asked_again(doctor):
    v = visit(doctor, DOLO)
    r = ask(desk(v), "set_patient", "his name is Ravi", **RAVI)
    assert r["saved"] == {"name": "Ravi"} and "age" in r["next"] and doctor.see(v["id"])["patient"]["age"] is None


def test_the_doctor_can_skip_a_question(doctor):
    d = desk(visit(doctor, DOLO))
    assistant.review(d)
    assert ask(d, "skip_question", "I don't know, leave it")["next"] == "Call read_back."


def test_a_safety_warning_cannot_be_waved_through_by_voice(doctor):
    v = doctor.typed(Writer(extract={"speakers": [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}], "allergies": [{"to": "Penicillin", "lines": [2]}],
                                     "medicines": [{"name": "Augmentin", "strength": "625", "frequency": "BD", "duration": "5 days", "lines": [1]}]}), "Doctor: Take Augmentin 625 twice a day for 5 days\nPatient: I am allergic to penicillin", **RAVI)
    d = desk(v)
    assert "ALLERGY" in assistant.review(d)[1]
    asked = d.asked
    r = ask(d, "answer_question", "yes it is fine", answer="it is fine")
    assert not r["done"] and asked not in doctor.see(v["id"])["ok"]
    assert ask(d, "sign", "yes sign it")["done"] is False
    d.asked = asked
    assert ask(d, "answer_question", "remove it", answer="remove it")["done"] and doctor.see(v["id"])["rx"]["medicines"] == []


# ---- changing the prescription --------------------------------------------------------------------


@pytest.mark.parametrize(("instruction", "heard"), [("add Azithral 500 once a day", "give him a good antibiotic"), ("make Dolo 1000 mg", "make Dolo stronger"), ("add Pan 40", "add something for gas")])
def test_a_medicine_or_dose_nobody_said_never_gets_in(doctor, instruction, heard):
    v = visit(doctor, DOLO, who=RAVI)
    llm.set_llm(Writer(amend={"changes": [{"op": "add", "section": "medicines", "medicine": {"name": "Azithral", "strength": "500"}}]}))
    r = ask(desk(v), "change_prescription", heard, instruction=instruction)
    assert not r["done"] and "not heard" in r["why"] and len(doctor.see(v["id"])["rx"]["medicines"]) == 1


def test_a_change_that_was_said_is_made_and_spoken_back(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    llm.set_llm(Writer(amend={"changes": [{"op": "add", "section": "medicines", "medicine": {"name": "Pan", "strength": "40", "frequency": "OD", "morning": 1, "food": "before", "duration": "5 days"}}]}))
    r = ask(desk(v), "change_prescription", "add Pan 40 every morning before food for 5 days", instruction="add Pan 40 every morning before food for 5 days")
    assert r["done"] and r["say"].startswith("Added Pan 40, 1 in the morning before food, 5 days")


# ---- signing ----------------------------------------------------------------------------------------


def ready_to_sign(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    d = desk(v)
    return v, d, ask(d, "read_back", "read it")["read_exactly"]


def test_signing_needs_the_medicines_read_aloud_and_then_a_clear_yes(doctor):
    v, d, text = ready_to_sign(doctor)
    assert text == "Dolo 650, twice a day after food, 3 days."
    assert "not been read" in ask(d, "sign", "yes sign")["why"]  # asked for, but not spoken yet
    d.said = "Dolo, twice a day. Sign it?"  # the strength was left out
    assert not assistant.spoke(d) and "not been read" in ask(d, "sign", "yes")["why"]
    d.said = "Dolo 650, twice a day after food, 3 days. Sign it?"
    assert assistant.spoke(d)
    for unclear in ("hmm", "no, wait", "yes but change the Dolo", "don't sign", "వద్దు", "रुको"):
        assert ask(d, "sign", unclear)["done"] is False
    assert ask(d, "sign", "హా, సైన్ చెయ్యి")["done"] and doctor.see(v["id"])["state"] == "signed"


def test_a_change_after_the_reading_means_reading_again(doctor):
    v, d, text = ready_to_sign(doctor)
    d.said = text
    assistant.spoke(d)
    now = doctor.see(v["id"])
    assert doctor.save(now, advice=[{"id": "n1", "text": "Rest", "by": "doctor"}]).status_code == 200
    assert "not been read" in ask(d, "sign", "yes")["why"]


def test_if_scribe_does_not_read_it_word_for_word_the_computer_does(doctor):
    _, d, text = ready_to_sign(doctor)
    d.said = "Shall I sign?"
    assert not assistant.spoke(d) and assistant.read_exactly(d) == text and ask(d, "sign", "yes")["done"]


# ---- facts, and what is never said ---------------------------------------------------------------------


def test_look_up_tells_who_is_waiting_and_keeps_delicate_things_quiet(doctor):
    doctor.patient(name="Lakshmi")
    assert ask(desk(), "look_up", "who is next", what="today")["next_patient"].startswith("Lakshmi")
    v = doctor.typed(Writer(extract={"speakers": [], "habits": [{"text": "Drinks alcohol daily", "lines": [1]}], "complaints": [{"text": "Fever", "lines": [1]}]}), "fever and I drink daily", **RAVI)
    facts = json.dumps(ask(desk(v), "look_up", "read the prescription", what="prescription"))
    assert "Fever" in facts and "alcohol" not in facts


def test_scribe_is_stopped_when_it_names_a_medicine_nobody_mentioned(doctor):
    d = desk(visit(doctor, DOLO, who=RAVI))
    assert assistant.strangers("You could give Azithral for this", d) == ["Azithral"]
    assert assistant.strangers("Dolo 650 twice a day", d) == []


# ---- the conversation itself -----------------------------------------------------------------------------


class Words:
    """The live recogniser: hears the script as soon as there is sound."""
    script = ""

    def __init__(self, emit, failed, hints=None):
        self.emit, self.told = emit, False

    def feed(self, pcm):
        if not self.told:
            self.told = True
            asyncio.get_running_loop().create_task(self.emit(1, self.script, True))

    def settle(self):
        pass

    def close(self):
        pass


def model(*events):
    """A voice model that does these things in order, and remembers what it was told."""
    seen = []

    class Link:
        async def hear(self, pcm):
            pass

        async def flush(self):
            pass

        async def tell(self, text):
            seen.append(text)

        async def result(self, call_id, name, body):
            seen.append((name, body))

        async def events(self):
            await asyncio.sleep(0.05)
            for e in events:
                yield e
            await asyncio.sleep(5)

    @asynccontextmanager
    async def connect(system, tools):
        seen.append(system)
        yield Link()
    return connect, seen


@asynccontextmanager
async def nobody(system, tools):
    raise agent.AgentUnavailable("busy")
    yield


def converse(doctor, monkeypatch, words, connect, query="", page=lambda m: {"ok": True}):
    monkeypatch.setattr(talk, "LiveText", Words)
    monkeypatch.setattr(agent, "connect", connect)
    monkeypatch.setattr(talk, "UNPROVEN_S", 0.6)
    monkeypatch.setattr(talk, "SLOW_S", 0.1)
    Words.script, out = words, []
    with doctor.http.websocket_connect(f"/v1/assistant?{query}") as ws:
        ws.send_bytes(b"\0" * 3200)
        while True:
            m = ws.receive()
            if m["type"] == "websocket.close":
                return out
            if m.get("bytes"):
                out.append({"type": "sound"})
                continue
            m = json.loads(m["text"])
            out.append(m)
            if m["type"] == "do":
                ws.send_text(json.dumps({"type": "did", "id": m["id"], **page(m)}))
            if m["type"] == "turn":
                ws.send_text(json.dumps({"type": "played", "asking": False}))
            if m["type"] == "end":
                return out


def kinds(out):
    return [m["type"] for m in out if m["type"] not in ("heard", "proven")]


def test_a_request_in_any_words_is_carried_out_by_the_page(doctor, monkeypatch):
    connect, _seen = model(("call", ("1", "start_visit", {})))
    out = converse(doctor, monkeypatch, "Hey Scribe, begin, I don't have his details", connect)
    assert [m["action"] for m in out if m["type"] == "do"] == ["start"] and kinds(out) == ["do", "end"]


def test_without_hey_scribe_nothing_is_done_and_nothing_is_said(doctor, monkeypatch):
    monkeypatch.setattr(talk.Talk, "prove", _quick_proof)
    connect, _ = model(("call", ("1", "finish_visit", {})), ("audio", b"\0\0"), ("turn", None))
    assert kinds(converse(doctor, monkeypatch, "I finished the tablets", connect, "recording=1")) == ["end"]


async def _quick_proof(self):
    await asyncio.sleep(0.1)
    if not self.proven.is_set():
        await self.end()
        raise talk.Ended


def test_go_private_does_not_wait_for_any_model(doctor, monkeypatch):
    out = converse(doctor, monkeypatch, "Hey Scribe, go private", nobody, "recording=1")
    assert [m["action"] for m in out if m["type"] == "do"] == ["private"]


@pytest.mark.parametrize(("words", "query", "action"), [("Hey Scribe, finish", "recording=1", "finish"), ("Hey Scribe, next patient Ravi, 45, male", "", "next"), ("Hey Scribe, start", "", "start")])
def test_the_basic_commands_work_when_the_voice_model_is_down(doctor, monkeypatch, words, query, action):
    assert [m["action"] for m in converse(doctor, monkeypatch, words, nobody, query) if m["type"] == "do"] == [action]


def test_when_it_cannot_help_it_says_so(doctor, monkeypatch):
    out = converse(doctor, monkeypatch, "Hey Scribe, what did I give him last time", nobody)
    assert "read" in kinds(out) and "busy" in next(m["text"] for m in out if m["type"] == "read")


def test_a_medicine_scribe_invents_is_cut_off(doctor, monkeypatch):
    connect, _ = model(("audio", b"\0\0"), ("said", "You could give Azithral. "), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, what should I give", connect)
    assert "hush" in kinds(out) and "for you to decide" in next(m["text"] for m in out if m["type"] == "read")


def test_a_medical_answer_is_held_back_before_a_sound_is_heard(doctor, monkeypatch):
    connect, _ = model(("audio", b"\0\0"), ("said", "Typhoid is usually treated with antibiotics for two weeks."), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, how is typhoid treated", connect)
    assert "sound" not in kinds(out) and [m["text"] for m in out if m["type"] == "read"] == [talk.ONLY_APP]


@pytest.mark.parametrize(("said", "stop"), [
    ("I can only help with the clinic app.", False), ("That is for the doctor to decide.", False), ("I cannot suggest antibiotics.", False), ("Which patient do you mean?", False),
    ("The maximum dose of paracetamol is 4 grams a day.", True), ("Typhoid is treated with antibiotics.", True), ("The score is 240 for 3.", True), (" ".join(["word"] * 30), True)])
def test_only_short_replies_about_the_app_are_spoken_without_an_action(said, stop):
    assert assistant.off_limits(said, "a question") is stop


def test_a_reply_ends_at_its_question_however_long_the_model_rambles(doctor, monkeypatch):
    connect, _ = model(("call", ("1", "look_up", {"what": "today"})), ("said", "What is the "), ("audio", b"\0\0"), ("said", "name? Vaccinate the dog. Signs of fleas"), *[("audio", b"\0" * 48000)] * 6, ("said", " and ticks."), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect)
    assert [m["text"] for m in out if m["type"] == "said"][-1] == "What is the name?" and kinds(out).count("sound") <= 4


def test_a_conversation_needs_a_clinic(doctor):
    with pytest.raises(WebSocketDisconnect), TestClient(app).websocket_connect("/v1/assistant") as ws:
        ws.receive_json()


def test_what_was_said_to_scribe_becomes_silence_in_the_recording(doctor):
    v = doctor.patient()["id"]
    grant = doctor.ok("POST", f"/v1/visits/{v}/start")["grant"]
    with core.transaction() as db:
        journal.store_pcm(db, v, grant["epoch"], b"\x01\x02" * 16000 * 4)
    doctor.ok("POST", f"/v1/visits/{v}/aside", json={"epoch": grant["epoch"], "start": 16000 + 800, "end": 32000 + 800})
    with core.transaction() as db:
        got = journal.assemble(db, v)
        assert db.scalar(select(AudioFrame.checksum).limit(1))
    assert got.seconds == 4 and got.lost_seconds == 0 and got.pcm[(16000 + 800) * 2 : (32000 + 800) * 2] == bytes(32000) and got.pcm[:4] == b"\x01\x02\x01\x02" and got.pcm[-2:] == b"\x01\x02"



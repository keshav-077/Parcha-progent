"""What Scribe may and may not do, whatever the voice model asks for."""
import asyncio
import json
import threading
import time
from contextlib import asynccontextmanager

import pytest
from app.api import talk, visits
from app.audio import assistant, journal
from app.audio.assistant import Desk
from app.config import get_settings
from app.db import core
from app.db.models import AudioFrame, Tenant
from app.main import app
from app.providers import agent, llm
from conftest import Writer
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect
from test_app import TWO_VISITS, Splitter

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


@pytest.mark.parametrize("name", ["start_visit", "next_patient"])
def test_after_a_signed_slip_the_form_opens_and_nobody_is_recorded(doctor, name):
    d = desk(doctor.sign(visit(doctor, DOLO, who=RAVI)))
    r = ask(d, name, "next patient", **RAVI)  # the model repeats who is on the screen
    assert r["screen"] == {"action": "home"} and r["say"] == assistant.WHO_IS_NEXT
    d.visit = ""
    r = ask(d, "next_patient", "Meena, 28, female", name="Meena", age=28, sex="F")
    assert r["screen"] == {"action": "next", "patient": {"name": "Meena", "age": 28, "sex": "F"}}


def test_who_is_waiting_already_is_called_in_without_a_question(doctor):
    signed = doctor.sign(visit(doctor, DOLO, who=RAVI))
    doctor.patient(name="Lakshmi Devi")
    for name in ("start_visit", "next_patient"):
        assert ask(desk(signed), name, "next patient")["screen"] == {"action": "next", "patient": {}}


def test_sign_it_heard_as_start_it_records_nobody(doctor):
    v, d, text = ready_to_sign(doctor)
    d.said = text
    assert assistant.spoke(d)
    r = ask(d, "start_visit", "Hey Scribe, start it", **RAVI)
    assert "screen" not in r and not r["done"] and "not signed" in r["why"].lower() and assistant.TO_SIGN in r["next"]
    assert doctor.see(v["id"])["state"] == "ready"
    assert ask(d, "sign", "yes")["done"]
    v, d, text = ready_to_sign(doctor)
    assert ask(d, "next_patient", "Hey Scribe, next patient")["screen"] == {"action": "home"}  # moving on is still possible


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


def test_a_yes_to_remove_or_keep_settles_nothing_and_is_not_asked_again(doctor):
    v = doctor.typed(Writer(extract={"speakers": [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}], "allergies": [{"to": "Penicillin", "lines": [2]}],
                                     "medicines": [{"name": "Augmentin", "strength": "625", "frequency": "BD", "duration": "5 days", "lines": [1]}]}), "Doctor: Take Augmentin 625 twice a day for 5 days\nPatient: I am allergic to penicillin", **RAVI)
    d = desk(v)
    assert "ALLERGY" in assistant.review(d)[1]
    asked = d.asked
    r = ask(d, "answer_question", "yes", answer="yes")
    assert not r["done"] and asked not in doctor.see(v["id"])["ok"] and r["next"] == "Call read_back."
    d.asked = asked
    assert ask(d, "answer_question", "keep it", answer="keep it")["done"] and asked in doctor.see(v["id"])["ok"]


def test_a_medicine_the_patient_is_allergic_to_is_removed_by_voice(doctor):
    v = penicillin(doctor)
    d = desk(v)
    assistant.review(d)
    assert ask(d, "answer_question", "remove it", answer="remove it")["done"] and doctor.see(v["id"])["rx"]["medicines"] == []


# ---- changing the prescription --------------------------------------------------------------------


@pytest.mark.parametrize(("instruction", "heard"), [("add Azithral 500 once a day", "give him a good antibiotic"), ("make Dolo 1000 mg", "make Dolo stronger"), ("add Pan 40", "add something for gas")])
def test_a_medicine_or_dose_nobody_said_never_gets_in(doctor, instruction, heard):
    v = visit(doctor, DOLO, who=RAVI)
    llm.set_llm(Writer(amend={"changes": [{"op": "add", "section": "medicines", "medicine": {"name": "Azithral", "strength": "500"}}]}))
    r = ask(desk(v), "change_prescription", heard, instruction=instruction)
    assert not r["done"] and "not heard" in r["why"] and len(doctor.see(v["id"])["rx"]["medicines"]) == 1


@pytest.mark.parametrize(("said", "number"), [("पैन फोर्टी ऐड करो", 40), ("పాన్ ఫార్టీ యాడ్ చెయ్యి", 40), ("डोलो सिक्स फिफ्टी", 650), ("Dolo six fifty", 650), ("ఆగ్మెంటిన్ సిక్స్ ట్వంటీ ఫైవ్", 625), ("అజిత్రాల్ ఫైవ్ హండ్రెడ్", 500)])
def test_numbers_said_in_english_and_written_in_indian_letters_are_heard(said, number):
    assert not assistant._grounded(f"Add it, {number} mg", said, assistant.Rx())
    assert assistant._grounded("Add it, 80 mg", said, assistant.Rx()) == "80"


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


def penicillin(doctor):
    return doctor.typed(Writer(extract={"speakers": [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}], "allergies": [{"to": "Penicillin", "lines": [2]}],
                                        "medicines": [{"name": "Augmentin", "strength": "625", "frequency": "BD", "duration": "5 days", "lines": [1]}]}),
                        "Doctor: Take Augmentin 625 twice a day for 5 days\nPatient: I am allergic to penicillin", **RAVI)


def empty(doctor, **who):
    v = doctor.patient(**(who or RAVI))
    doctor.ok("POST", f"/v1/visits/{v['id']}/by-hand")
    return doctor.see(v["id"])


def silent(doctor):
    """A visit in which nobody was heard."""
    v = doctor.patient(**RAVI)
    with core.transaction() as db:
        row = visits.load(db, desk().tenant, v["id"], lock=True)
        row.state, row.error_code = "failed", "NO_SPEECH"
    return v


CASES = {
    "never read aloud": (lambda dr: visit(dr, DOLO, who=RAVI), "Dolo 650, twice a day after food, 3 days.", "Should I sign it?"),
    "empty": (empty, "The prescription is empty.", "Should I sign it anyway?"),
    "nobody was heard": (silent, "No speech was heard, so the prescription is empty.", "Should I sign it anyway?"),
    "a small thing": (lambda dr: visit(dr, TELMA, who=RAVI), "Telma has no strength. Telma, 1 in the morning after food, 1 month.", "Should I sign it anyway?"),
    "no name and no age": (lambda dr: empty(dr, name="Walk-in patient", age=None, sex="F"), "The prescription is empty. The name and age are missing.", "Should I sign it anyway?"),
    "a danger": (penicillin, "Careful: allergy to Penicillin. Augmentin is Amoxicillin + Clavulanic acid. Augmentin 625, twice a day, 5 days.", "Should I sign it anyway?"),
}


@pytest.mark.parametrize("yes", ["yes", "sign it", "ok", "Hey Scribe, sign it", "హా, సైన్ చెయ్యి", "no problem, sign it", "wait... ok, sign it anyway"])
@pytest.mark.parametrize("case", CASES)
def test_one_message_one_question_and_then_the_doctor_is_obeyed(doctor, case, yes):
    make, says, question = CASES[case]
    v = make(doctor)
    d = desk(v)
    r = ask(d, "sign", "Hey Scribe, sign it")
    assert not r["done"] and r["read_exactly"] == says and r["question"] == question
    assert doctor.see(v["id"])["state"] != "signed"
    assert ask(d, "sign", yes)["say"] == "Signed." and doctor.see(v["id"])["state"] == "signed"


@pytest.mark.parametrize("no", ["no", "no, wait", "don't sign", "don't sign it yet", "sign it later", "వద్దు", "रुको", "సైన్ చేయొద్దు", "yes but wait"])
def test_a_no_signs_nothing(doctor, no):
    v = empty(doctor)
    d = desk(v)
    ask(d, "sign", "sign it")
    assert ask(d, "sign", no)["done"] is False and doctor.see(v["id"])["state"] == "ready"


@pytest.mark.parametrize("other", ["follow up after one week", "hmm", "how is the pain today?", "సాయంత్రం రండి"])
def test_the_model_alone_never_signs(doctor, other):
    v, d, _ = ready_to_sign(doctor)
    assert ask(d, "sign", other)["done"] is False and doctor.see(v["id"])["state"] == "ready"


def test_what_was_read_aloud_is_signed_without_a_question(doctor):
    v, d, _ = ready_to_sign(doctor)
    assert ask(d, "sign", "sign it")["say"] == "Signed." and doctor.see(v["id"])["state"] == "signed"
    assert ask(d, "sign", "sign it")["say"] == "It is signed."


def test_what_was_said_counts_in_the_next_conversation(doctor):
    v, _, _ = ready_to_sign(doctor)
    later = desk(v)
    assert "just asked whether to sign" in assistant.situation(later)
    assert ask(later, "sign", "Hey Scribe, sign it")["done"]


def test_after_a_change_only_what_is_new_is_said(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    d = desk(v)
    ask(d, "sign", "sign it")
    llm.set_llm(Writer(amend={"changes": [{"op": "add", "section": "medicines", "medicine": {"name": "Pan", "strength": "40", "frequency": "OD", "morning": 1, "duration": "5 days"}}]}))
    d.to_read, d.signing = None, False
    assert ask(d, "change_prescription", "add Pan 40 every morning for 5 days", instruction="add Pan 40 every morning for 5 days")["say"].startswith("Added Pan 40")
    assert ask(d, "sign", "sign it")["done"]  # both have been said
    v = visit(doctor, DOLO, who=RAVI)
    d = desk(v)
    ask(d, "sign", "sign it")
    now = doctor.see(v["id"])
    assert doctor.save(now, medicines=[*now["rx"]["medicines"], {"id": "n1", "name": "Pan", "strength": "40", "frequency": "OD", "pattern": "1-0-0", "duration": "5 days", "by": "doctor"}]).status_code == 200
    r = ask(d, "sign", "sign it")  # typed on the screen
    assert "Pan 40" in r["read_exactly"] and "Dolo" not in r["read_exactly"]


def test_many_open_things_are_one_message(doctor):
    many = [{"name": n, "lines": [1]} for n in ("Telma", "Amlong", "Metformin")]
    r = ask(desk(visit(doctor, *many, who=RAVI, text="Doctor: Take Telma, Amlong and Metformin\nPatient: no allergies")), "sign", "sign it")
    assert "more on the screen" in r["read_exactly"] and r["read_exactly"].count(" has no ") == 2 and "?" not in r["read_exactly"]


def test_sign_it_answers_whatever_scribe_was_asking(doctor):
    v = visit(doctor, DOLO)
    d = desk(v)
    assert "name, age and sex" in assistant.review(d)[1]
    r = ask(d, "sign", "just sign it")
    assert r["read_exactly"].startswith("Dolo 650") and "missing" not in r["read_exactly"]  # that was asked a moment ago
    assert ask(d, "sign", "yes")["done"] and doctor.see(v["id"])["patient"]["age"] is None


@pytest.mark.parametrize("wrong", ["start_visit", "change_prescription", "read_back", "answer_question", "skip_question"])
def test_sign_it_is_an_order_even_if_the_model_makes_something_else_of_it(doctor, wrong):
    v, d, _ = ready_to_sign(doctor)
    assert ask(d, wrong, "Hey Scribe, sign it")["say"] == "Signed." and doctor.see(v["id"])["state"] == "signed"


def test_sign_and_print_prints_after_the_yes(doctor):
    d = desk(empty(doctor))
    assert "screen" not in ask(d, "sign", "sign and print", print=True)
    assert ask(d, "sign", "yes")["screen"] == {"action": "print"}


def test_what_is_unclear_is_not_on_the_signed_slip(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    held = {**v["rx"]["medicines"][0], "id": "x1", "name": "Azithral", "strength": "500", "held": True}
    nameless = {**v["rx"]["medicines"][0], "id": "x2", "name": "", "strength": "", "heard": ""}
    assert doctor.save(v, medicines=[*v["rx"]["medicines"], held, nameless]).status_code == 200
    d = desk(v)
    r = ask(d, "sign", "sign it")
    assert "One medicine has no name and will be left out" in r["read_exactly"]
    assert ask(d, "sign", "yes")["done"]
    assert [m["name"] for m in doctor.see(v["id"])["rx"]["medicines"]] == ["Dolo"]
    paper = str([doctor.ok("GET", f"/v1/visits/{v['id']}/{x}") for x in ("copy?lang=en", "note", "fhir")])
    assert "Dolo" in paper and "Azithral" not in paper
    with core.transaction() as db:
        assert core.unpack(visits.latest(db, v["id"], "signed").payload)["unanswered"]
    doctor.ok("POST", f"/v1/visits/{v['id']}/reopen")
    assert len(doctor.see(v["id"])["rx"]["medicines"]) == 3  # nothing is lost: it is still a question


def test_scribe_never_says_its_own_name_aloud():
    """Its microphone would hear it, and that must not count as a call."""
    assert "scribe" not in assistant.TO_SIGN.lower()

def test_if_scribe_does_not_read_it_word_for_word_the_computer_does(doctor):
    _, d, text = ready_to_sign(doctor)
    d.said = "Shall I sign?"
    assert not assistant.spoke(d) and assistant.read_exactly(d) == text
    assert ask(d, "sign", "yes")["done"]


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
        reads_words = False

        def accept(self):
            pass

        def drop(self):
            pass

        def current(self, call_id=""):
            return True

        async def begin(self):
            pass

        async def hear(self, pcm):
            seen.extend(["speech"] * (pcm[0] == 1))

        async def flush(self):
            seen.append("flush")

        async def context(self, text):
            seen.append(text)

        async def tell(self, text):
            seen.append(text)

        async def result(self, call_id, name, body):
            seen.append((name, body))

        async def events(self):
            await asyncio.sleep(0.05)
            for e in events:
                if isinstance(e, float):
                    await asyncio.sleep(e)
                else:
                    yield e
            await asyncio.sleep(5)

    @asynccontextmanager
    async def connect(system, tools, *_):
        seen.append(system)
        yield Link()
    return connect, seen


@asynccontextmanager
async def nobody(system, tools, *_):
    raise agent.AgentUnavailable("busy")
    yield


class Ear:
    """Hears speech in frames that begin with 1."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.spoken = self.quiet = 0.0
        self.starts, self.speaking = 0, False

    def feed(self, pcm):
        was, self.speaking = self.speaking, pcm[0] == 1
        self.quiet = 0.0 if self.speaking else self.quiet + 0.1
        self.spoken += 0.1 * self.speaking
        self.starts += self.speaking and not was
        return self.speaking and not was


def listener(late=()):
    """Like Sarvam: it brings the words itself and reads aloud what it is given. `late`: what the model decides by itself, meanwhile."""
    connect, seen = model()

    @asynccontextmanager
    async def words(system, tools, *_):
        async with connect(system, tools) as link:
            says = asyncio.Queue()
            for event in late:
                asyncio.get_running_loop().call_later(0.5, says.put_nowait, event)

            async def result(call_id, name, body):
                seen.append((name, body))
                await says.put(("said", f"{body['read_exactly']} {body['question']}" if "read_exactly" in body else body["say"]))
                await says.put(("turn", None))

            async def events():
                while True:
                    yield await says.get()
            link.reads_words, link.result, link.events = True, result, events
            link.current = lambda call_id="": not call_id  # once it is carried out, its own request is an old one
            yield link
    return words, seen


def test_sign_it_and_the_yes_need_no_model(doctor, monkeypatch):
    v = empty(doctor)
    connect, seen = listener()
    out = converse(doctor, monkeypatch, "Hey Scribe, sign it", connect, f"visit={v['id']}&sure=1", sound=[0, 1, 1, 1, 1, *[0] * 12], more=3)
    assert ("sign") in [x[0] for x in seen if isinstance(x, tuple)] and "empty" in next(x[1]["read_exactly"] for x in seen if isinstance(x, tuple))
    assert "whose" in kinds(out) and doctor.see(v["id"])["state"] == "ready"
    connect, seen = listener()  # it was asked a moment ago
    converse(doctor, monkeypatch, "Hey Scribe, sign it", connect, f"visit={v['id']}&sure=1", sound=[0, 1, 1, 1, 1, *[0] * 12], more=3)
    assert doctor.see(v["id"])["state"] == "signed"


def test_the_question_is_heard_although_the_model_decided_too(doctor, monkeypatch):
    v = penicillin(doctor)
    connect, _ = listener([("call", ("m1", "sign", {}))])
    out = converse(doctor, monkeypatch, "Hey Scribe, sign it", connect, f"visit={v['id']}&sure=1", sound=[0, 1, 1, 1, 1, *[0, 0.1] * 14], more=3)
    said = [m["text"] for m in out if m["type"] == "said"]
    assert len(said) == 1 and said[0].startswith("Careful: allergy to Penicillin. Augmentin is Amoxicillin") and said[0].endswith("Should I sign it anyway?")


def test_the_patients_yes_signs_nothing_and_nothing_is_said(doctor, monkeypatch):
    """EC08"""
    v, _, _ = ready_to_sign(doctor)
    connect, seen = listener()
    out = converse(doctor, monkeypatch, "Yes, sign it.", connect, f"visit={v['id']}&sure=1", page=lambda m: {"ok": m["type"] != "whose"}, sound=[0, 1, 1, 1, 1, *[0] * 12], more=1)
    assert "whose" in kinds(out) and doctor.see(v["id"])["state"] == "ready"
    assert not {"said", "clip", "read"} & set(kinds(out)) and any("spoken by the patient" in str(x) for x in seen)


def converse(doctor, monkeypatch, words, connect, query="", page=lambda m: {"ok": True}, sound=(), more=0.3):
    """`sound`: 1 a tenth of a second of speech, 0 of quiet, a fraction: that many seconds pass."""
    monkeypatch.setattr(talk.turns, "Ear", Ear)
    monkeypatch.setattr(talk, "MORE_S", more)
    monkeypatch.setattr(talk, "ANSWER_S", max(more, 0.3))
    monkeypatch.setattr(talk, "LiveText", Words)
    monkeypatch.setattr(agent, "connect", connect)
    monkeypatch.setattr(talk, "UNPROVEN_S", 0.6)
    monkeypatch.setattr(talk, "SLOW_S", 3.5 if sound else 0.1)
    monkeypatch.setattr(talk, "WAIT_S", 0.1)
    Words.script, out = words, []
    with doctor.http.websocket_connect(f"/v1/assistant?{query}") as ws:
        ws.send_bytes(b"\0" * 3200)

        def play():
            for x in sound:
                if x in (0, 1):
                    ws.send_bytes(bytes([x]) * 3200)
                else:
                    time.sleep(x)
        if sound:
            threading.Thread(target=play, daemon=True).start()
        while True:
            m = ws.receive()
            if m["type"] == "websocket.close":
                return out
            if m.get("bytes"):
                out.append({"type": "sound"})
                continue
            m = json.loads(m["text"])
            out.append(m)
            if m["type"] in ("do", "whose"):
                ws.send_text(json.dumps({"type": "did", "id": m["id"], **page(m)}))
            if m["type"] == "turn":
                ws.send_text(json.dumps({"type": "played", "asking": m["asking"]}))
            if m["type"] == "clip":
                ws.send_text(json.dumps({"type": "played", "clip": m["name"]}))
            if m["type"] == "end":
                return out


def kinds(out):
    return [m["type"] for m in out if m["type"] not in ("heard", "proven")]


def test_a_request_in_any_words_is_carried_out_by_the_page(doctor, monkeypatch):
    connect, _seen = model(("call", ("1", "start_visit", {})))
    out = converse(doctor, monkeypatch, "Hey Scribe, begin, I don't have his details", connect)
    assert [m["action"] for m in out if m["type"] == "do"] == ["start"] and kinds(out) == ["clip", "do", "end"] and out[-3]["name"] == "listening"


def test_scribe_asks_who_the_new_patient_is_and_waits_for_the_answer(doctor, monkeypatch):
    connect, seen = model(1.2, ("call", ("1", "next_patient", {})), ("said", assistant.WHO_IS_NEXT), ("audio", b"\0\0"), ("turn", None),
                          0.3, ("words", (2, "Meena, 28, female", True)), ("call", ("2", "next_patient", {"name": "Meena", "age": 28, "sex": "F"})))
    out = converse(doctor, monkeypatch, "Hey Scribe, next patient", connect, sound=(*ON, *OFF, *OFF, 0.5), more=3.0)
    assert [(m["action"], m.get("patient")) for m in out if m["type"] == "do"] == [("home", None), ("next", {"name": "Meena", "age": 28, "sex": "F"})]
    assert [m["name"] for m in out if m["type"] == "clip"] == ["listening"] and next(m for m in out if m["type"] == "turn")["asking"]
    assert next(x for x in seen if x[0] == "next_patient")[1]["done"]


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


ON = (1, 1, 1)
OFF = (0,) * 12


def test_nothing_is_done_while_the_doctor_only_pauses(doctor, monkeypatch):
    """The model answers in the pause. The doctor goes on, so the first half is dropped and only the whole request counts."""
    connect, seen = model(0.2, ("call", ("1", "finish_visit", {})), ("cancelled", None), 0.8, ("call", ("2", "start_visit", {})))
    out = converse(doctor, monkeypatch, "Hey Scribe, we are not done, start again", connect, sound=(*ON, 0, 0, 0, 0, 0.5, *ON, *OFF))
    assert [m["action"] for m in out if m["type"] == "do"] == ["start"] and seen.count("flush") == 2
    assert [k for k in kinds(out) if k in ("thinking", "hearing")] == ["thinking", "hearing", "thinking"]


def test_a_reply_prepared_in_a_pause_is_not_heard(doctor, monkeypatch):
    connect, _ = model(0.2, ("audio", b"\0\0"), ("said", "Which one?"), ("interrupted", None), 0.8, ("call", ("1", "look_up", {"what": "today"})), ("said", "Nobody is waiting."), ("audio", b"\0\0"), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect, sound=(*ON, 0, 0, 0, 0, 0.5, *ON, *OFF))
    assert [m["text"] for m in out if m["type"] == "said"] == ["Nobody is waiting."] and kinds(out).count("sound") == 1


def test_an_unfinished_sentence_is_waited_for_and_then_asked_about(doctor, monkeypatch):
    monkeypatch.setattr(talk, "THINK_S", 1.0)
    connect, seen = model(0.1, ("call", ("1", "wait_for_more", {})), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, the name is", connect, sound=(*ON, *OFF, *OFF, 1.0))
    assert ("wait_for_more", {"done": False, "why": "The doctor has not gone on.", "next": "Ask in a few words for the part that is missing."}) in seen
    assert "do" not in kinds(out)


def test_only_hey_scribe_is_answered_with_yes_doctor(doctor, monkeypatch):
    monkeypatch.setattr(talk, "THINK_S", 1.0)
    connect, _ = model(0.1, ("call", ("1", "wait_for_more", {})), ("turn", None))
    assert [m["name"] for m in converse(doctor, monkeypatch, "Hey Scribe", connect, sound=(*ON, *OFF, *OFF, *OFF)) if m["type"] == "clip"] == ["yes"]


@pytest.mark.parametrize("events", [[("call", ("1", "stop_talking", {}))], [("turn", None)]])
def test_it_never_ends_without_a_word_after_hey_scribe(doctor, monkeypatch, events):
    connect, _ = model(*events)
    assert [m["name"] for m in converse(doctor, monkeypatch, "Hey Scribe, mumble", connect) if m["type"] == "clip"] == ["again"]


@pytest.mark.parametrize(("query", "listens"), [("", True), ("recording=1", False)])
def test_it_listens_on_after_speaking_but_not_into_a_recorded_visit(doctor, monkeypatch, query, listens):
    connect, _ = model(("call", ("1", "look_up", {"what": "today"})), ("said", "Nobody is waiting."), ("audio", b"\0\0"), ("turn", None))
    out = converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect, query)
    assert next(m for m in out if m["type"] == "turn")["listen"] is listens


def test_a_connection_made_ready_takes_no_sound_until_it_is_begun(doctor, monkeypatch):
    connect, seen = model(("call", ("1", "start_visit", {})))
    monkeypatch.setattr(get_settings(), "spare_connections", 1)
    monkeypatch.setattr(talk, "LiveText", Words)
    monkeypatch.setattr(agent, "connect", connect)
    Words.script = "Hey Scribe, start"
    with doctor.http.websocket_connect("/v1/assistant?spare=1") as ws:
        ws.send_bytes(b"\1" * 3200)
        time.sleep(0.3)
        assert not any("TODAY'S LIST" in str(x) for x in seen)
        ws.send_text(json.dumps({"type": "begin", "visit": "", "recording": False, "voice": "normal", "language": "", "sure": False}))
        ws.send_bytes(b"\0" * 3200)
        got = []
        while not got or got[-1]["type"] != "do":
            got.append(ws.receive_json())
        assert got[-1]["action"] == "start" and any("TODAY'S LIST" in str(x) for x in seen)


def two_patients(doctor):
    return doctor.typed(Splitter(), TWO_VISITS, **RAVI)


def test_a_blocked_signature_says_what_the_problem_is_and_explains_it(doctor):
    d = desk(two_patients(doctor))
    message = assistant.review(d)[1]
    assert "someone new" in message and "Come in" in message and "Is it all Ravi" in message and "on the screen" not in message
    r = ask(d, "explain", "what's that?")
    assert "started talking" in r["why"] and "Come in" in str(r["was_said"]) and "move the second part" in r["choices"]


def test_two_patients_are_separated_by_voice_only_after_a_yes(doctor):
    v = two_patients(doctor)
    d = desk(v)
    assistant.review(d)
    r = ask(d, "separate_patients", "move it to a new patient", choice="move_second")
    assert not r["done"] and "shall I move the second part" in r["next"] and len(doctor.ok("GET", "/v1/day")["visits"]) == 1
    assert not ask(d, "separate_patients", "no wait", choice="move_second")["done"]
    r = ask(d, "separate_patients", "yes", choice="move_second")
    assert r["done"] and "new slip" in r["say"] and len(doctor.ok("GET", "/v1/day")["visits"]) == 2


def test_it_is_all_one_patient_needs_only_the_yes_to_that_question(doctor):
    d = desk(two_patients(doctor))
    assistant.review(d)
    assert ask(d, "separate_patients", "yes, all Ravi", choice="all_one_patient")["done"]


def test_a_warning_is_explained_but_delicate_words_are_not_read_out(doctor):
    v = doctor.typed(Writer(extract={"speakers": [{"id": "Doctor", "role": "doctor"}, {"id": "Patient", "role": "patient"}], "allergies": [{"to": "Penicillin", "lines": [2]}],
                                     "medicines": [{"name": "Augmentin", "strength": "625", "frequency": "BD", "duration": "5 days", "lines": [1]}]}), "Doctor: Take Augmentin 625 twice a day for 5 days\nPatient: I have HIV and I am allergic to penicillin", **RAVI)
    r = ask(desk(v), "explain", "why can't I sign?")
    assert "allergic" in r["why"] and "was_said" not in r and "remove it, or keep it" in r["choices"]


@pytest.mark.parametrize(("name", "args", "seconds"), [("go_private", {}, 0.35), ("start_visit", {}, 0.9), ("change_prescription", {"instruction": "add Dolo"}, 2.2),
                                                       ("change_prescription", {"instruction": "add Dolo 650 three times a day"}, 1.2), ("change_prescription", {"instruction": "remove Dolo"}, 1.2)])
def test_a_bare_medicine_is_waited_for_longest(name, args, seconds):
    assert assistant.patience(name, args) == seconds


def test_a_medicine_added_without_strength_is_asked_about_at_once(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    llm.set_llm(Writer(amend={"changes": [{"op": "add", "section": "medicines", "medicine": {"name": "Pan", "frequency": "OD", "morning": 1, "duration": "5 days"}}]}))
    r = ask(desk(v), "change_prescription", "add Pan every morning for 5 days", instruction="add Pan every morning for 5 days")
    assert r["done"] and "strength" in r["next"]


def test_the_dose_is_read_aloud_too(doctor):
    v = visit(doctor, {"name": "Ascoril", "form": "syrup", "dose": "5 ml", "frequency": "TDS", "duration": "5 days", "lines": [1]}, who=RAVI, text="Doctor: Take Ascoril syrup 5 ml three times a day for 5 days\nPatient: no allergies")
    rx = assistant.Rx.model_validate(v["rx"])
    text = " ".join(assistant.reading(rx))
    assert "5 ml" in text
    assert not assistant.was_read(rx, text, "Ascoril syrup, three times a day") and assistant.was_read(rx, text, "Ascoril syrup, 5 ml, three times a day, for five days")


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




@pytest.mark.parametrize("words", ["Hey Scribe", "scribe", "Hey, Scribe."])
@pytest.mark.parametrize("name", ["start_visit", "set_voice", "next_patient", "finish_visit"])
def test_nothing_is_done_when_only_its_name_was_said(doctor, monkeypatch, words, name):
    """The model guesses when it hears only its name: on a microphone with a hard noise filter it opened a visit five times in eight."""
    connect, _ = model(0.1, ("call", ("1", name, {"mode": "off"})), ("turn", None))
    monkeypatch.setattr(talk, "MORE_S", 1.0)
    out = converse(doctor, monkeypatch, words, connect, "sure=1", sound=(*ON, *OFF, *OFF, *OFF))
    assert "do" not in kinds(out)


@pytest.mark.parametrize(("words", "action"), [("Hey Scribe, start", "start"), ("Hey Scribe, next patient.", "next"), ("Hey Scribe", ""), ("Hey Scribe, start Dolo 650", ""), ("we are done with the tablets", ""), ("Hey Scribe, don't start", "")])
def test_only_the_bare_command_skips_the_model(words, action):
    from app.audio import commands
    assert commands.plain(words) == action


# ---- whose words are they? --------------------------------------------------------------------

def last(out):
    return next(m for m in reversed(out) if m["type"] == "end")


def test_words_not_meant_for_scribe_stay_in_the_visit(doctor, monkeypatch):
    connect, _ = model(("call", ("1", "stop_talking", {})))
    out = converse(doctor, monkeypatch, "Hey Scribe, the fever comes at night", connect, "recording=1")
    assert kinds(out) == ["end"] and last(out)["mine"] is False and "did nothing" in last(out)["note"]


def test_a_request_is_taken_out_of_the_visit(doctor, monkeypatch):
    connect, _ = model(("call", ("1", "look_up", {"what": "today"})), ("said", "Nobody is waiting."), ("audio", b"\0\0"), ("turn", None))
    assert last(converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect, "recording=1"))["mine"] is True


def test_a_talk_that_goes_on_is_not_a_request(doctor, monkeypatch):
    monkeypatch.setattr(talk, "TALK_S", 1.0)
    monkeypatch.setattr(talk, "UNPROVEN_S", 9)
    out = converse(doctor, monkeypatch, "", model(3.0)[0], "recording=1&sure=1", sound=[1] * 60)
    assert "do" not in kinds(out) and last(out)["mine"] is False


def test_an_interrupted_visit_can_be_finished_by_voice(doctor):
    v = doctor.ok("POST", "/v1/patients", json={"name": "Ravi"})
    doctor.ok("POST", f"/v1/visits/{v['id']}/start")
    assert ask(desk(v, "we are done"), "finish_visit")["screen"]["action"] == "finish"  # the page was reloaded: the microphone is off


def test_hey_scribe_again_while_it_listens_is_answered_again(doctor, monkeypatch):
    connect, _ = model(2.0, ("words", (2, "Hey Scribe", True)), 4.0)
    out = converse(doctor, monkeypatch, "Hey Scribe", connect, "recording=1", sound=(*ON, *OFF, *OFF, 1.9, *ON, *OFF, *OFF), more=2.0)
    assert [m["name"] for m in out if m["type"] == "clip"] == ["yes", "yes"]


def test_a_sound_without_words_does_not_leave_it_hanging(doctor, monkeypatch):
    monkeypatch.setattr(talk, "NOTHING_S", 0.5)
    monkeypatch.setattr(talk, "UNPROVEN_S", 9)
    out = converse(doctor, monkeypatch, "", model(5.0)[0], "recording=1&sure=1", sound=(*ON, *OFF, *OFF, 0.8))
    assert last(out)["type"] == "end" and "do" not in kinds(out)


def test_an_answer_given_later_is_heard_to_its_end(doctor, monkeypatch):
    """The last word is seconds old when the answer begins. That is no reason to cut it off: "Meena, 28, female" had lost the age."""
    monkeypatch.setattr(talk, "NOISE_S", 0.6)
    monkeypatch.setattr(talk, "MOMENT_S", 0.4)  # nothing answers: "One moment", and then it must end by itself
    monkeypatch.setattr(talk, "NOTHING_S", 1.2)
    connect, seen = model(0.3, ("call", ("1", "look_up", {"what": "today"})), ("said", "Who is it?"), ("audio", b"\0\0"), ("turn", None), 5.0)
    converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect, sound=(*ON, *OFF, 1.5, *[1] * 15, 0.3, *OFF), more=2.0)
    ends = [i for i, x in enumerate(seen) if x == "flush"]
    assert len(ends) == 2 and seen[ends[0] : ends[1]].count("speech") == 15


def test_the_timer_of_one_sentence_does_not_end_the_next(doctor, monkeypatch):
    """Scribe asks, the doctor answers a few seconds later: the timer of the first request must not close the conversation."""
    monkeypatch.setattr(talk, "NOTHING_S", 1.6)
    connect, _ = model(0.3, ("call", ("1", "look_up", {"what": "today"})), ("said", "Nobody is waiting. Shall I start?"), ("audio", b"\0\0"), ("turn", None),
                       1.6, ("words", (2, "yes start", True)), ("call", ("2", "start_visit", {})))
    out = converse(doctor, monkeypatch, "Hey Scribe, who is waiting", connect, sound=(*ON, *OFF, 1.2, *ON, *OFF), more=3.0)
    assert [m["action"] for m in out if m["type"] == "do"] == ["start"]

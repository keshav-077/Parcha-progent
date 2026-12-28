"""The hear, decide, speak agent, against a stand-in that talks the way Sarvam documents it."""
import asyncio
import json

import pytest
from app.api import talk
from app.audio import assistant
from app.config import get_settings
from app.providers import agent, sarvam
from test_assistant import DOLO, RAVI, TELMA, ask, converse, desk, kinds, model, visit


class Ears:
    """Hears what the test tells it to."""
    def __init__(self):
        self.sent, self.queue = [], asyncio.Queue()

    async def send(self, raw):
        self.sent.append(json.loads(raw)["event"])

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.queue.get())

    def final(self, text):
        self.queue.put_nowait({"event": "transcript.final", "utterance_idx": 0, "text": text})


class Brain:
    def __init__(self, *answers, status=200):
        self.answers, self.asked, self.status = list(answers), [], status

    async def post(self, url, json, **_):
        self.asked.append(json)
        await asyncio.sleep(0.05)
        body = {"choices": [{"message": self.answers.pop(0) if self.answers else {"content": "All right."}}]}
        return type("R", (), {"status_code": self.status, "json": lambda _self: body})()


def call(name, **args):
    return {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


async def spoken(text, voice=""):
    yield b"\0\0"


def run(brain, script, monkeypatch):
    """Plays the script on a link and returns the events that came out."""
    monkeypatch.setattr(sarvam, "speech", spoken)

    async def main():
        ears = Ears()
        link, out = sarvam.Link(ears, brain, "SYSTEM", assistant.TOOLS), []

        async def collect():
            async for e in link.events():
                out.append(e)
        jobs = [asyncio.create_task(link._guard(link.listen())), asyncio.create_task(collect())]
        await script(link, ears)
        await asyncio.sleep(0.2)
        for j in jobs:
            j.cancel()
        return out, ears.sent, link
    return asyncio.run(main())


def test_the_name_alone_never_reaches_the_model(monkeypatch):
    async def script(link, ears):
        ears.final("Hey Scribe")
    brain = Brain()
    out, _, _ = run(brain, script, monkeypatch)
    assert brain.asked == [] and [k for k, _ in out] == ["words"]


def test_both_halves_of_a_sentence_are_one_request(monkeypatch):
    async def script(link, ears):
        ears.final("Hey Scribe add Dolo")
        await asyncio.sleep(0.15)
        ears.final("650 three times a day")
    brain = Brain(call("change_prescription", instruction="add Dolo"), call("change_prescription", instruction="add Dolo 650 three times a day"))
    out, _, _ = run(brain, script, monkeypatch)
    assert [k for k, _ in out if k != "words"] == ["call", "interrupted", "call"]
    assert brain.asked[-1]["messages"][-1]["content"] == "Hey Scribe add Dolo 650 three times a day"


def test_half_a_number_is_never_current_while_the_rest_is_being_recognised(monkeypatch):
    seen = []

    async def script(link, ears):
        await link.begin()
        await link.flush()
        ears.final("Hey Scribe my registration number is 456")
        await asyncio.sleep(0.15)
        seen.append(link.current("c1"))
        await link.begin()  # "7 8"
        seen.append(link.current("c1"))
        await link.flush()
        seen.append(link.current("c1"))
        link.drop()
        ears.final("78")
        await asyncio.sleep(0.15)
        seen.append(link.current("c1"))
    brain = Brain(call("set_letterhead", field="reg_no", value="456"), call("set_letterhead", field="reg_no", value="45678"))
    run(brain, script, monkeypatch)
    assert seen == [True, False, False, True] and brain.asked[-1]["messages"][-1]["content"].endswith("456 78")


def test_the_room_between_two_sentences_is_neither_sent_nor_taken_for_speech(monkeypatch):
    """A microphone with hiss: only speech opens an utterance, and the hiss after it keeps nothing waiting."""
    async def script(link, ears):
        for _ in range(9):
            await link.hear(b"\1" * 3200)  # hiss
        await link.begin()
        await link.hear(b"\1" * 3200)
        await link.flush()
        ears.final("Hey Scribe sign it")
        await link.hear(b"\1" * 3200)  # hiss again
        await asyncio.sleep(0.15)
        assert link.current("c1")
    out, sent, _ = run(Brain(call("read_back")), script, monkeypatch)
    assert sent == ["speech_start", *["audio_input"] * 7, "speech_end"] and any(k == "call" for k, _ in out)


def test_the_medicines_are_read_word_for_word_without_the_model(monkeypatch):
    async def script(link, ears):
        ears.final("Hey Scribe sign it")
        await asyncio.sleep(0.15)
        await link.result("c1", "read_back", {"done": True, "read_exactly": "Dolo 650, twice a day.", "next": "Read this aloud"})
    brain = Brain(call("read_back"))
    out, _, _ = run(brain, script, monkeypatch)
    assert ("said", "Dolo 650, twice a day. Should I sign it?") in out and len(brain.asked) == 1


def test_only_fitting_actions_are_offered_and_in_the_right_form(doctor, monkeypatch):
    async def script(link, ears):
        link.allowed = lambda: assistant.RECORDING
        ears.final("Hey Scribe we are done")
    brain = Brain(call("finish_visit"))
    run(brain, script, monkeypatch)
    offered = {t["function"]["name"]: t["function"] for t in brain.asked[0]["tools"]}
    assert set(offered) == assistant.RECORDING and "sign" not in offered and offered["set_patient"]["parameters"]["type"] == "object"
    assert {t["name"] for t in assistant.TOOLS} == assistant.RECORDING | assistant.READY | assistant.SIGNED | assistant.PAUSED | assistant.ALWAYS


def test_no_credit_left_is_a_failure_not_a_silence(monkeypatch):
    async def script(link, ears):
        ears.final("Hey Scribe start")

    async def main():
        ears, link = Ears(), None
        link = sarvam.Link(ears, Brain(status=402), "S", assistant.TOOLS)
        job = asyncio.create_task(link._guard(link.listen()))
        ears.final("Hey Scribe start")
        with pytest.raises(sarvam.Failed):
            async for _ in link.events():
                pass
        job.cancel()
    asyncio.run(main())


def test_gemini_takes_over_with_the_words_already_heard(doctor, monkeypatch):
    connect, seen = model(("call", ("1", "start_visit", {})))
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def first_fails(system, tools, provider="gemini", hints=None):
        if provider == "gemini":
            async with connect(system, tools) as link:
                yield link
            return

        class Broken:
            reads_words = True

            async def context(self, text):
                pass

            async def begin(self):
                pass

            async def hear(self, pcm):
                pass

            async def events(self):
                yield "words", (0, "Hey Scribe, start please", True)
                await asyncio.sleep(0.05)
                raise agent.AgentUnavailable("brain HTTP 402")
        yield Broken()
    monkeypatch.setattr(agent, "order", lambda: ["sarvam", "gemini"])
    monkeypatch.setattr(agent, "rest", lambda name: seen.append(f"resting {name}"))
    out = converse(doctor, monkeypatch, "", first_fails, "sure=1")
    assert [m["action"] for m in out if m["type"] == "do"] == ["start"]
    assert "resting sarvam" in seen and any("start please" in str(x) for x in seen)


@pytest.mark.parametrize(("text", "code"), [("Dolo 650, twice a day.", "en-IN"), ("Dolo చేర్చాను, రోజుకి మూడు సార్లు", "te-IN"), ("Dolo जोड़ दिया", "hi-IN"), ("Dolo சேர்த்துவிட்டேன்", "ta-IN")])
def test_the_voice_follows_the_language(text, code):
    assert sarvam.language(text) == code and code in sarvam.VOICES


# ---- the new actions ----------------------------------------------------------------------------


def test_undo_takes_back_the_last_voice_change(doctor):
    from app.providers import llm
    from conftest import Writer
    v = visit(doctor, DOLO, who=RAVI)
    d = desk(v)
    assert not ask(d, "undo_last_change", "undo that")["done"]
    llm.set_llm(Writer(amend={"changes": [{"op": "remove", "section": "medicines", "id": v["rx"]["medicines"][0]["id"]}]}))
    assert ask(d, "change_prescription", "remove Dolo", instruction="remove Dolo")["done"] and doctor.see(v["id"])["rx"]["medicines"] == []
    assert ask(d, "undo_last_change", "undo that")["done"] and doctor.see(v["id"])["rx"]["medicines"][0]["name"] == "Dolo"


def test_deleting_needs_a_yes_and_a_signed_one_stays(doctor):
    v = visit(doctor, DOLO, who=RAVI)
    d = desk(v)
    r = ask(d, "delete_visit", "delete this visit")
    assert not r["done"] and "Ravi" in r["next"]
    assert not ask(d, "delete_visit", "no, stop")["done"] and doctor.see(v["id"])
    assert ask(d, "delete_visit", "yes, delete it")["done"] and doctor.ok("GET", "/v1/day")["visits"] == []
    signed = doctor.sign(visit(doctor, DOLO, who=RAVI))
    d = desk(signed)
    ask(d, "delete_visit", "delete this visit")
    assert not ask(d, "delete_visit", "yes")["done"] and doctor.see(signed["id"])["state"] == "signed"


def test_the_letterhead_is_saved_only_as_heard_and_after_a_yes(doctor):
    d = desk()
    assert "not heard" in ask(d, "set_letterhead", "my registration number is 12345", field="reg_no", value="99999")["why"]
    assert not ask(d, "set_letterhead", "my registration number is 12345", field="reg_no", value="12345")["done"]
    assert ask(d, "set_letterhead", "yes", field="reg_no", value="12345")["done"] and doctor.ok("GET", "/v1/me")["profile"]["reg_no"] == "12345"


def test_a_signed_one_can_be_corrected_and_shared_by_voice(doctor):
    v = visit(doctor, DOLO, TELMA, who=RAVI)
    assert not ask(desk(v), "send_whatsapp", "send it")["done"]
    v = doctor.sign(v)
    assert ask(desk(v), "patient_copy_language", "in Telugu", language="Telugu")["screen"] == {"action": "copy", "language": "te"}
    assert ask(desk(v), "correct_signed", "correct it")["done"] and doctor.see(v["id"])["state"] == "ready"


def test_sarvam_is_first_when_it_has_a_key_and_rests_after_a_failure(monkeypatch):
    monkeypatch.setattr(get_settings(), "sarvam_api_key", "x")
    monkeypatch.setattr(get_settings(), "gemini_api_key", "y")
    monkeypatch.setattr(agent, "_resting", {})
    assert agent.order() == ["sarvam", "gemini"]
    agent.rest("sarvam")
    assert agent.order() == ["gemini"]


assert talk and kinds  # used by the fixtures above

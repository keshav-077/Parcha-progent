"""Private mode: who can turn listening off by voice, what is destroyed, and what must never set it off."""
import asyncio
import time

import numpy as np
import pytest
from app.api import live as socket
from app.audio import commands, privacy, voice_pause
from app.providers import llm, speech
from conftest import Writer, drain, hears
from test_app import SECOND, frame, send, stored


@pytest.mark.parametrize("text", [
    "Hey Scribe, go private.", "hey scribe private mode please", "Okay Scribe, stop listening for some time.", "Hey, Scribe. Stop.", "Take Dolo twice a day. Hey Scribe, pause.",
    "हे स्क्राइब, प्राइवेट", "हे स्क्राइब, थोड़ी देर सुनना बंद करो", "హే స్క్రైబ్, ప్రైవేట్ మోడ్", "హే స్క్రైబ్, ఆపండి", "ஹே ஸ்கிரைப், பிரைவேட்", "Off the record, doctor.", "Please don't record this.",
    "यह रिकॉर्ड मत करो", "ఇది రికార్డ్ చేయొద్దు", "రికార్డింగ్ ఆపండి", "recording band karo", "మైక్ ఆపండి డాక్టర్ గారు, పర్సనల్ విషయం.", "Please turn off the mic, doctor.", "He scribbled. Go private."])
def test_heard_at_once(text):
    assert voice_pause.mentions_pause(text)


@pytest.mark.parametrize("text", [
    "Hey Scribe, stop Telma from today.", "You can go private or government for the scan.", "Hey Scribe, don't go private.", "He has scrub typhus. It is a private hospital.", "She described a personal problem.", "Don't record your sugar after food.",
    "Did you stop recording your BP?", "Take this parcha to the medical shop.", "I have pain in my private parts.", "The ECG recording was normal.", "BP ki tablet band karo", "రాత్రి మాత్ర ఆపండి", "Hey Scribe."])
def test_ordinary_talk_does_not_stop_it(text):
    assert not voice_pause.mentions_pause(text)


def test_an_unfinished_command_waits_for_its_end():
    assert voice_pause.spot(["Hey", "Scribe,", "stop"], finished=False) is None
    assert voice_pause.spot(["Dolo", "650.", "Hey", "Scribe,", "go", "private"], finished=False) == 2


class FakeLive:
    """Live words are handed in by the test instead of a speech service."""
    says = None

    def __init__(self, emit, failed):
        self.emit, self.heard = emit, 0

    async def feed_later(self):
        for turn, text, done in self.says.get(self.heard, []):
            await self.emit(turn, text, done)

    def feed(self, pcm):
        self.heard += 1
        asyncio.get_running_loop().create_task(self.feed_later())

    def new_stretch(self):
        pass

    def close(self):
        pass


@pytest.fixture
def talk(doctor, monkeypatch):
    monkeypatch.setattr(socket, "LiveText", FakeLive)
    monkeypatch.setattr(privacy, "WAIT_S", 0.05)

    def run(says, frames=30, answer=None):
        FakeLive.says = says
        v = doctor.patient()
        grant = doctor.ok("POST", f"/v1/visits/{v['id']}/start")["grant"]
        ws = doctor.http.websocket_connect(f"/v1/visits/{v['id']}/audio-stream").__enter__()
        seen = []
        for n in range(frames):
            ws.send_bytes(frame(grant, n))
            time.sleep(0.004)
        deadline = time.monotonic() + 1.0
        saved = 0
        while time.monotonic() < deadline:
            m = ws.receive_json()
            if m["type"] == "saved" or m["type"] == "refused":
                saved += 1
            else:
                seen.append(m)
            if saved == frames and (not answer or any(x["type"] == answer for x in seen)):
                break
        return v, ws, grant, seen
    return run


def test_the_trigger_word_destroys_what_followed(doctor, talk):
    llm.set_llm(Writer())
    says = {10: [(1, "Fever for three days.", True)], 20: [(2, "Hey Scribe, go", False)], 22: [(2, "Hey Scribe, go private.", False)], 24: [(2, "Hey Scribe go private I have", True)]}
    v, ws, grant, seen = talk(says, 40, "stopped")
    stop = next(m for m in seen if m["type"] == "stopped")
    assert (stop["turn"], stop["words"], stop["how"]) == (2, 0, "said")
    assert stop["cutoff_sample"] <= 2 * SECOND  # frame 20, less half a second
    assert doctor.see(v["id"])["state"] == "paused" and stored() <= stop["cutoff_sample"]
    assert send(ws, frame(grant, 99))["code"] == "AFTER_CUTOFF"
    assert not [m for m in seen if m["type"] == "text" and "I have" in m["text"]]


def test_a_request_in_the_patients_own_words(doctor, talk):
    llm.set_llm(Writer(guard={"private": [1]}))
    v, _, _, seen = talk({15: [(1, "Doctor, can you switch that computer thing off, it is personal.", True)]}, 30, "stopped")
    stop = next(m for m in seen if m["type"] == "stopped")
    assert stop["how"] == "meant" and doctor.see(v["id"])["state"] == "paused" and stored() <= 1.1 * SECOND


def test_ordinary_sentences_are_judged_together(doctor, talk, monkeypatch):
    monkeypatch.setattr(privacy, "WAIT_S", 1.0)
    w = Writer()
    llm.set_llm(w)
    v, _, _, _ = talk({5: [(1, "Fever for three days.", True)], 7: [(2, "Any cough?", True)], 9: [(3, "No cough.", True)]}, 60)
    until = time.monotonic() + 4
    while not w.calls and time.monotonic() < until:
        time.sleep(0.05)
    asked = [u for t, u in w.calls if t == "guard"]
    assert len(asked) == 1 and "3. No cough." in asked[0] and doctor.see(v["id"])["state"] == "recording"


def test_when_unsure_it_holds_and_a_voice_opinion_decides(doctor, talk, monkeypatch):
    for opinion, end, state in ((False, "go_on", "recording"), (True, "stopped", "paused")):
        clips = []
        monkeypatch.setattr(speech, "wants_private", lambda pcm, o=opinion, c=clips: c.append(len(pcm)) or o)
        llm.set_llm(Writer(guard={"unsure": [1]}))
        v, _, _, seen = talk({15: [(1, "Keep that machine away.", True)]}, 30, end)
        kinds = [m["type"] for m in seen if m["type"] != "text"]
        assert kinds == ["hold", end] and clips[0] > 0 and doctor.see(v["id"])["state"] == state


def test_no_ai_means_a_question_not_a_guess(doctor, talk, monkeypatch):
    monkeypatch.setattr(speech, "wants_private", lambda pcm: None)
    llm.set_llm(Writer(down=["guard"]))
    v, _, _, seen = talk({15: [(1, "Doctor please keep that recording thing off now.", True)]}, 30, "hold")
    hold = next(m for m in seen if m["type"] == "hold")
    assert doctor.see(v["id"])["state"] == "recording"
    assert doctor.ok("POST", f"/v1/visits/{v['id']}/pause", json={"epoch": 1, "cutoff_sample": hold["cutoff_sample"]})["cutoff"] == hold["cutoff_sample"]
    assert stored() == hold["cutoff_sample"]
    _, _, _, seen = talk({15: [(1, "The ECG recording was normal.", True)]}, 30)
    assert not [m for m in seen if m["type"] == "hold"]


def test_forgetting_the_last_minute(doctor):
    v = doctor.patient()
    url = f"/v1/visits/{v['id']}"
    for epoch in (1, 2):
        grant = doctor.ok("POST", url + "/start")["grant"]
        with doctor.http.websocket_connect(url + "/audio-stream") as ws:
            for n in range(30):
                send(ws, frame(grant, n))
        assert doctor.http.post(url + "/forget", json={"seconds": 5}).status_code == 409  # still listening
        doctor.ok("POST", url + "/pause", json={"epoch": epoch, "cutoff_sample": 3 * SECOND})
    got = doctor.ok("POST", url + "/forget", json={"seconds": 5})
    assert got["cuts"] == {"2": 0, "1": SECOND} and got["forgotten"] == 5 and stored() == SECOND
    assert doctor.ok("POST", url + "/forget", json={"seconds": 5})["forgotten"] == 1 and stored() == 0


def test_forgotten_audio_is_not_reported_as_lost(doctor):
    hears(("A", "fever"))
    llm.set_llm(Writer())
    v = doctor.patient()
    url = f"/v1/visits/{v['id']}"
    grant = doctor.ok("POST", url + "/start")["grant"]
    with doctor.http.websocket_connect(url + "/audio-stream") as ws:
        for n in range(100):
            send(ws, frame(grant, n))
    doctor.ok("POST", url + "/pause", json={"epoch": 1, "cutoff_sample": 10 * SECOND})
    doctor.ok("POST", url + "/forget", json={"seconds": 6})
    doctor.ok("POST", url + "/finish", json={"captured": {"1": 4 * SECOND}})
    drain()
    assert doctor.see(v["id"])["lost"] == 0


def test_a_patient_who_does_not_want_it(doctor):
    v = doctor.ok("POST", "/v1/patients", json={"name": "Asha", "age": 30, "sex": "F", "no_recording": True})
    url = f"/v1/visits/{v['id']}"
    assert v["patient"]["no_recording"] and doctor.http.post(url + "/start").json()["code"] == "NOT_WILLING"
    assert doctor.ok("POST", url + "/by-hand")["state"] == "ready"
    w = doctor.patient("Ravi")
    doctor.ok("PUT", f"/v1/patients/{w['patient']['id']}", json={"name": "Ravi", "no_recording": True})
    assert doctor.http.post(f"/v1/visits/{w['id']}/start").status_code == 403
    doctor.ok("PUT", f"/v1/patients/{w['patient']['id']}", json={"name": "Ravi", "no_recording": False})
    assert doctor.ok("POST", f"/v1/visits/{w['id']}/start")["state"] == "recording"


@pytest.mark.parametrize("invented", [False, True])
@pytest.mark.parametrize(("second", "guard", "how"), [("మైక్ ఆపండి డాక్టర్ గారు", {}, "said"), ("ये सब मत लिखिए", {"private": [1]}, "meant"), ("no cough", {}, None), ("", {}, None)])
def test_a_sentence_the_live_words_skipped_is_heard_by_a_second_listener(monkeypatch, second, guard, how, invented):
    clips, stops = [], []
    monkeypatch.setattr(speech, "second_ear", lambda pcm: clips.append(len(pcm) / 32000) or ([(second, 0.5)] if second else []))
    llm.set_llm(Writer(guard=guard))
    loud, quiet = (np.tile(np.array([v, -v], "<i2"), 800).tobytes() for v in (4000, 20))

    async def scene():
        async def stop(said, h):
            stops.append((said, h))

        async def nothing(*_):
            pass
        g, at = privacy.Guard(stop, nothing, nothing), 0

        async def sound(pcm, n):
            nonlocal at
            for _ in range(n):
                at += 1600
                g.hear(pcm, at)
        await sound(quiet, 10)
        await sound(loud, 10)
        await g.words(1, "Fever for three days.", True)  # these words arrived: no gap
        await sound(quiet, 5)
        assert not clips
        await sound(loud, 10)
        if invented:  # the last sentence over again, then nonsense that keeps changing
            for text in ("for three days.", "for three days.", "use the cart", "find a palindrome"):
                await g.words(2, text, False)
        await sound(loud, 10)
        await sound(quiet, 5)
        await asyncio.sleep(0.2)
        g.close()
    asyncio.run(scene())
    assert invented or (len(clips) == 1 and 2 < clips[0] < 4)
    assert [h for _, h in stops] == ([how] if how else [])
    if how:
        assert (stops[0][0].turn, stops[0][0].word) == ((2, 0) if invented else (1, 4)) and 1.4 * SECOND < stops[0][0].at < 3.6 * SECOND


def test_a_sentence_wiped_off_the_screen_is_checked(monkeypatch):
    stops = []
    monkeypatch.setattr(speech, "second_ear", lambda pcm: [("మైక్ ఆపండి డాక్టర్ గారు", 0.4)])
    llm.set_llm(Writer())

    async def scene():
        async def stop(said, how):
            stops.append((said.turn, said.word, how))

        async def nothing(*_):
            pass
        g = privacy.Guard(stop, nothing, nothing)
        for n, text in enumerate(("Maaya kaapandi doctor", "Maaya kaapandi doctor garu personal", "Step 3: check the array")):
            g.hear(bytes(32000 * 2), (n + 1) * 2 * SECOND)
            await g.words(2, text, False)
        await asyncio.sleep(0.1)
        g.close()
    asyncio.run(scene())
    assert stops == [(2, 0, "said")]


@pytest.mark.parametrize(("second", "opinion", "want"), [
    ([("Hey Scribe, go private.", 0.2)], None, [(3, "said")]), (None, True, [(3, "meant")]), (None, None, [(0, "told")]), ([], None, [(0, "told")]), (None, False, []),
    ([("Hey Scribe, what", 0.2)], None, [(0, "told")]), ([("आईये बच्चे", 0.0)], True, [(3, "meant")])])
def test_a_glimpse_of_the_trigger_word_is_followed_up(monkeypatch, second, opinion, want):
    """Its name alone is no request for privacy: if nobody can tell what followed, the doctor is warned and the visit goes on."""
    seen = []
    monkeypatch.setattr(privacy, "CALLED_S", 0.05)
    monkeypatch.setattr(privacy, "RETRY_S", 0.02)
    monkeypatch.setattr(speech, "second_ear", lambda pcm: second)
    monkeypatch.setattr(speech, "wants_private", lambda pcm: opinion)
    llm.set_llm(Writer(down=["guard"]))

    async def scene():
        async def stop(said, how):
            seen.append((said.turn, how))

        async def hold(said):
            seen.append((said.turn, "asked"))

        async def nothing(*_):
            pass
        async def deaf():
            seen.append((0, "told"))
        g = privacy.Guard(stop, hold, nothing, deaf)
        for n, text in enumerate(("in the evening. Hey", "in the evening. Hey Scribe, go", "in the evening.", "in the evening.")):
            g.hear(bytes(8000), (n + 1) * 4000)
            await g.words(3, text, False)
        await asyncio.sleep(0.25)
        g.close()
    asyncio.run(scene())
    assert seen == want


@pytest.mark.parametrize(("text", "asks"), [("Doctor sahab, woh machine band kar dijiye", True), ("డాక్టర్ గారు ఆ మెషీన్ ఆపండి", True), ("रिकॉर्ड मत कीजिए ये सब", True), ("Doctor, please switch that thing off, it is a personal matter", True), ("The ECG recording was normal", False), ("यह दवा बंद कर दो", False)])
def test_without_any_ai_a_likely_request_is_still_asked_about(text, asks):
    assert bool(privacy.MACHINE.search(text) and privacy.REFUSE.search(text)) is asks


@pytest.mark.parametrize(("first", "backup", "want"), [("yes", None, True), ("no", None, False), ("unsure", None, None), (None, "yes", True), (None, "no", None), (None, None, None)])
def test_only_the_better_listener_may_say_no(monkeypatch, first, backup, want):
    import httpx
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "gemini_api_key", "x")
    replies = iter([first, backup])

    def post(*_, **__):
        said = next(replies)
        text = '{"heard": "no, no fever", "answer": "' + str(said) + '"}'
        return httpx.Response(200 if said else 429, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})
    monkeypatch.setattr(speech.httpx, "post", post)
    assert speech.wants_private(bytes(64000)) is want


def test_the_doctor_is_told_when_nobody_could_listen(monkeypatch):
    told = []
    monkeypatch.setattr(privacy, "RETRY_S", 0.02)
    monkeypatch.setattr(speech, "second_ear", lambda pcm: None)
    monkeypatch.setattr(speech, "wants_private", lambda pcm: None)

    async def scene():
        async def nothing(*_):
            pass

        async def deaf():
            told.append(1)
        g = privacy.Guard(nothing, nothing, nothing, deaf)
        g.hear(bytes(64000), 32000)
        await g._second_ear(1, 0, 0, 32000)
    asyncio.run(scene())
    assert told == [1]


def test_late_words_after_a_break_cut_from_before_it():
    async def nothing(*_):
        pass
    stops = []

    async def stop(said, how):
        stops.append(said.at)

    async def scene():
        g = privacy.Guard(stop, nothing, nothing)
        g.hear(bytes(64000), 32000)
        await g.words(1, "Fever for three days.", True)
        g.hear(bytes(64000), 64000)
        g.interrupted()
        g.hear(bytes(64000), 96000)
        await g.words(2, "Hey Scribe, go private.", False)
    asyncio.run(scene())
    assert stops == [32000]


def test_when_both_listeners_are_busy_it_tries_again(monkeypatch):
    seen, answers = [], iter([None, [("మైక్ ఆపండి డాక్టర్ గారు", 0.0)]])
    monkeypatch.setattr(privacy, "RETRY_S", 0.02)
    monkeypatch.setattr(speech, "second_ear", lambda pcm: next(answers))
    monkeypatch.setattr(speech, "wants_private", lambda pcm: None)

    async def scene():
        async def stop(said, how):
            seen.append(how)

        async def nothing(*_):
            pass
        g = privacy.Guard(stop, nothing, nothing)
        g.hear(bytes(64000), 32000)
        await g._second_ear(1, 0, 0, 32000)
        g.close()
    asyncio.run(scene())
    assert seen == ["said"]


# ---- commands read live, by rules ---------------------------------------------------------------


@pytest.mark.parametrize(("text", "action", "patient"), [
    ("Hey Scribe, next patient, Ravi Kumar, 45 years, male.", "next", {"name": "Ravi Kumar", "age": 45, "sex": "M"}),
    ("Hey Scribe next patient Ravi", "next", {"name": "Ravi"}),
    ("hey scribe new patient lakshmi devi age 32 female phone 9848012345", "next", {"name": "Lakshmi Devi", "age": 32, "sex": "F", "phone": "9848012345"}),
    ("Hey describe, next patient name is Kesav, forty five, male", "next", {"name": "Kesav", "age": 45, "sex": "M"}),
    ("Hey Scribe, new patient, baby Arjun, 8 months, boy.", "next", {"name": "Arjun", "age": 0.7, "sex": "M"}),
    ("హే స్క్రైబ్, కొత్త పేషెంట్, పేరు లక్ష్మి, వయసు 32, ఆడ", "next", {"age": 32, "sex": "F"}),
    ("Hey Scribe, కొత్త పేషెంట్ పేరు లక్ష్మి, వయస్సు 32, ఆడ.", "next", {"name": "Lakshmi", "age": 32, "sex": "F"}),
    ("Hey Scribe, put the patient పేరు Lakshmi, వయస్సు 32", "next", {"name": "Lakshmi", "age": 32}),
    ("Hey Scribe, अगला मरीज रमेश शर्मा, 50 साल, पुरुष", "next", {"age": 50, "sex": "M"}),
    ("Kesav, 21, male", "next", {"name": "Kesav", "age": 21, "sex": "M"}),
    ("Hey Scribe, start", "start", {}),
    ("Hey Scribe, शुरू करो", "start", {}),
    ("Hey Scribe finish", "finish", {}),
    ("Hey Scribe, అయిపోయింది", "finish", {}),
    ("Hey Scribe, go private", "private", {}),
    ("Hey Scribe, what is the weather today?", "none", {}),
    ("", "none", {}),
])
def test_commands_are_read_from_the_live_words(text, action, patient):
    q = commands.quick(text)
    assert q["action"] == action and patient.items() <= q["patient"].items() and (patient or not q["patient"])


@pytest.mark.parametrize(("text", "want"), [
    ("My name is Keshava.", {"name": "Keshava"}), ("నా పేరు రవి", {"name": "Ravi"}), ("I am 45 years old", {"age": 45}), ("Sure, 39, I'm a male.", {"sex": "M"}),
    ("My name is Doctor Rao", {}), ("I have fever for 3 days", {}), ("I smoked 20 years ago", {}), ("I am 3 months pregnant", {}), ("What is your name?", {}), ("Hey Scribe, next patient name is Lakshmi, age 32", {}),
])
def test_details_overheard_in_talk_need_a_plain_statement(text, want):
    assert commands.overheard(text) == want


@pytest.mark.parametrize("text", ["I finished the tablets", "Come back next week with the report", "Can you describe the pain? Start from the beginning", "The new patient form is there, Ravi, 45, male", "He subscribed, done"])
def test_a_false_alarm_never_becomes_a_command(text):
    assert commands.quick(text, sure=False)["action"] == "none"


@pytest.mark.parametrize(("text", "action"), [("twice a day for three days. Hey Scribe, finish", "finish"), ("Hey describe, next patient Ravi", "next"), ("హే స్క్రైబ్, start", "start"), ("Scribe, finish", "finish")])
def test_a_real_call_is_found_even_after_other_words(text, action):
    assert commands.quick(text, sure=False)["action"] == action


@pytest.mark.parametrize(("text", "stops"), [("Hey Scribe, pause", True), ("Hey Scribe, can you please pause", True), ("Hey Scribe, go private", True), ("Hey Scribe, this is personal", True),
                                             ("Hey Scribe, she has a personal problem at home", False), ("Hey Scribe, the pain is a secret from his wife", False)])
def test_ordinary_words_after_its_name_do_not_stop_the_recording(text, stops):
    from app.audio import voice_pause
    assert (voice_pause.spot(text.split()) is not None) is stops


# ---- the doctor forgot to finish --------------------------------------------------------------


@pytest.mark.parametrize("text", ["Next patient, please.", "Thank you, doctor. Next patient please.", "Okay, send the next patient in.", "Call the next patient.", "अगला पेशेंट भेजिए।", "నెక్స్ట్ పేషెంట్ ని పంపండి.", "agla patient bhejo"])
def test_the_next_patient_is_called_in(text):
    assert commands.calls_next(text, True) is not None


@pytest.mark.parametrize("text", ["Hello, I am the next patient.", "Are you the next patient?", "Give this to the next patient.", "Hey Scribe, next patient.", "The next patient is not here yet.", "Take the next tablet at night.", "Next week, please.", "Next."])
def test_talk_about_the_next_patient_is_not_a_call(text):
    assert commands.calls_next(text, True) is None


def test_an_unfinished_sentence_is_not_yet_a_call():
    assert commands.calls_next("Next patient", False) is None and commands.calls_next("Thanks. Next patient, please. Hello", False) == 1


def test_the_page_is_asked_when_the_next_patient_is_called(doctor, talk):
    llm.set_llm(Writer())
    says = {8: [(1, "No fever.", True)], 20: [(2, "Next patient, please.", True)], 22: [(2, "Next patient, please.", True)], 24: [(3, "My knee hurts.", True)]}
    v, _ws, _, seen = talk(says, 30, "next")
    asked = [m for m in seen if m["type"] == "next"]
    assert len(asked) == 1 and (asked[0]["turn"], asked[0]["words"]) == (2, 0) and SECOND <= asked[0]["cutoff_sample"] <= 2 * SECOND
    assert doctor.see(v["id"])["state"] == "recording"  # only the doctor's answer, or none, ends it

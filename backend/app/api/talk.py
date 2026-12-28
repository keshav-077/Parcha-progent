"""One conversation with Scribe over a socket: the doctor's voice in, Scribe's voice and the page's actions out.

Two listeners run side by side. The live recogniser shows the words, proves that "Hey Scribe" was really said, and is what
every name and number is checked against. The voice model understands and answers. If it cannot be reached, fixed rules
still start, finish, call the next patient and go private. "Go private" never waits for a model.

A pause is not the end. After a third of a second of quiet the voice model is already asked, and it decides from the meaning
while the quiet goes on. Nothing is carried out or heard until it has been quiet long enough for that request. If the doctor
goes on speaking, what the model prepared is dropped and both parts are one request.
"""
import asyncio
import json
import logging
import re
import time
from collections import deque

from fastapi import HTTPException, WebSocket, WebSocketDisconnect

from app.api import auth, visits
from app.api.live import _same_origin
from app.audio import assistant, commands, turns
from app.audio.assistant import Desk
from app.config import SAMPLE_RATE, get_settings
from app.db.core import transaction
from app.providers import agent
from app.providers.live import LiveText

log = logging.getLogger("parcha.talk")
ANSWER_S = 8.0  # after a question, no "Hey Scribe" is needed for this long
MORE_S = 6.0  # and after anything else Scribe says: "what's that?"
PLAIN_S = 0.7  # of quiet before a plain "start", "next patient" or "we are done" is carried out
NAME_S = 1.2  # seconds of speech: "Hey Scribe" alone is shorter
EARLY_S = 0.35  # of quiet: the model is asked already
SPEAK_S = 0.9  # of quiet before Scribe's own words are heard
THINK_S = 3.5  # after "add Dolo and...": how long to wait before asking for the rest
NOISE_S = 2.5  # somebody else keeps talking: no new words for this long is an end too
MOMENT_S = 2.2  # without any sign, "one moment please"
SPARE_S = 240.0  # a connection made ready before it is needed is given up after this long
LONGEST_S = 120.0
UNPROVEN_S = 4.0  # the device woke, but nobody said "Hey Scribe". Longer while the same sentence is still being spoken
NOTHING_S = 7.0  # of quiet after something was heard, and still no answer
TALK_S = 9.0  # so much speech without a request, during a visit, is the visit itself
VISIT = "That sounded like the visit, so I did nothing. Say “Hey Scribe” when you need me."
WAIT_S = 6.0  # and this much more before saying that the service is busy
SLOW_S = 3.5  # the model has not reacted to words the rules understand
LONGEST_REPLY = 30  # words; the read-back may be longer
WHOSE_S = 3.0  # for the page to compare a voice
SAID_FIRST = ("start_visit", "next_patient", "finish_visit")  # confirmed when decided; if it then fails, Scribe says why
ONLY_APP = "I can only help with the clinic app. Medical decisions are yours, doctor."
BUSY = "The voice service is busy. You can say start, finish, next patient, or go private."


# During a visit "my name is Ravi, I am 45" is the patient talking to the doctor, not a request.
OWN = re.compile(r"(?i)\b(my name|i am|i'm|mera|meri|mujhe|naa|naaku|naku|en peru|enakku)\b|मेरा|मेरी|मुझे|నా |నాకు|என் |எனக்கு|ನನ್ನ|എന്റെ|আমার|મારું|ਮੇਰਾ")


class Ended(Exception):
    pass


class Talk:
    def __init__(self, ws: WebSocket, desk: Desk, *, sure: bool, review: bool, voice: str, language: str):
        self.ws, self.desk, self.review, self.voice, self.language = ws, desk, review, voice, language
        self.proven, self.over, self.acted = asyncio.Event(), asyncio.Event(), False
        if sure or review:
            self.proven.set()
        self.lock, self.sound = asyncio.Lock(), asyncio.Queue(maxsize=600)
        self.turns: dict[int, str] = {}
        self.mark = 0  # how much of the words was said before Scribe last spoke
        self.model_heard = ""
        self.waiting: dict[int, asyncio.Future] = {}
        self.count = 0
        self.timer: asyncio.Task | None = None
        self.tasks: set[asyncio.Task] = set()
        self.settled = asyncio.Event()
        self.live: LiveText | None = None
        self.link = None  # the conversation with the voice model
        self.ruled = -1  # the sentence that was carried out without asking the model
        self.waiting_for_more = False
        self.used = review  # an app action or fact stands behind what Scribe says
        self.replying = False
        self.spoken = False  # Scribe is speaking, or has just spoken
        self.ear = turns.Ear() if turns.available() else None
        self.asked_model = False  # this pause was already handed to the model
        self.playing = False  # Scribe's voice is in the room: the page sends silence
        self.answers = 0  # how often Scribe has answered since "Hey Scribe"
        self.sorry = 0
        self.greeted = False
        self.ruling = False
        self.busy = False  # something is being written: do not hang up
        self.begun = asyncio.Event()
        self.more = asyncio.Event()  # more than the name was said: the model may hear it
        if sure or review:
            self.more.set()  # a tap on the badge: there is no name in the sound
        self.word_at = 0.0  # when the last new word was recognised
        self.moment: asyncio.Task | None = None
        self.own_words = agent.order()[0] == "sarvam"  # the provider brings the live words itself
        self.tape: deque[bytes] = deque(maxlen=150)  # the last seconds, in case another provider has to take over
        self.pause_at = 0  # how often speech had begun when the model was asked
        self.since: dict[str, float] = {}
        self.sentence_no = 0  # counts pauses and answers: a timer for one sentence must not end another

    # ---- small things ---------------------------------------------------------------------------

    def spawn(self, job) -> asyncio.Task:
        task = asyncio.create_task(job)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def send(self, **message) -> None:
        async with self.lock:
            if not self.over.is_set():
                await self.ws.send_json(message)

    async def end(self, why: str = "done", mine: bool = True, note: str = "") -> None:
        """`mine`: it was meant for Scribe, so it is taken out of the visit. If not, the visit keeps those words."""
        if not self.over.is_set():
            log.info("scribe ended: %s mine=%s called=%s", why, mine, self.proven.is_set())
            await self.send(type="end", mine=mine, **({"note": note} if note else {}))
            self.over.set()

    async def not_mine(self, why: str) -> None:
        """Patient and doctor are talking to each other: do nothing, say nothing, and leave their words in the visit."""
        self.calm()
        await self.end(why, mine=False, note=VISIT if self.proven.is_set() else "")

    def among_people(self) -> bool:
        """During a visit, and Scribe has not asked anything: what is heard may be for somebody else."""
        return self.desk.recording and not (self.review or self.answers or self.acted or self.waiting_for_more)

    def words(self) -> str:
        return " ".join(self.turns[n] for n in sorted(self.turns)).strip()

    def note(self) -> None:
        """What counts as said: everything so far, and what came after Scribe last spoke."""
        text = self.words()
        self.desk.everything = f"{text} {self.model_heard}".strip()
        self.desk.heard = f"{text[self.mark :]} {self.model_heard}".strip()

    def rest(self, seconds: float) -> None:
        """End quietly unless something more is said."""
        async def later():
            await asyncio.sleep(seconds)
            await self.end()
        self.stir()
        self.timer = self.spawn(later())

    def stir(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def clock(self, step: str) -> None:
        """Times of one exchange, never what was said."""
        now = time.monotonic()
        if step == "pause":
            self.since = {"pause": now - EARLY_S}
        elif self.since and step not in self.since:
            self.since[step] = now
            log.info("scribe timing %s=%.2f s after the last word provider=%s", step, now - self.since["pause"], "sarvam" if self.own_words else "gemini")

    async def clip(self, name: str) -> None:
        """A few words the page keeps, heard at once."""
        self.calm()
        self.clock("clip")
        self.playing = True
        await self.send(type="clip", name=name)
        self.word_at = 0.0

    def calm(self) -> None:
        if self.moment is not None:
            self.moment.cancel()
            self.moment = None

    def soon(self) -> None:
        """If nothing is heard for a while: "One moment please"."""
        async def later():
            await asyncio.sleep(MOMENT_S)
            if self.proven.is_set() and not (self.replying or self.over.is_set() or self.playing or self.only_called()):
                self.moment = None
                await self.clip("moment")
        self.calm()
        self.moment = self.spawn(later())

    async def lost(self, why: str) -> None:
        """Scribe was called and has nothing to say: tell the doctor once, then listen again. Afterwards, end quietly."""
        self.calm()
        if self.only_called():  # nothing was asked yet: greet() answers
            return self.rest(MORE_S)
        if self.proven.is_set() and not (self.sorry > 1 or self.answers or self.acted or self.review):
            self.sorry += 1
            log.info("scribe did not understand: %s", why)
            await self.clip("again" if self.sorry == 1 else "help")
            self.rest(MORE_S)
        else:
            log.info("scribe ended without a word: %s called=%s", why, self.proven.is_set())
            await self.end()

    # ---- pauses ---------------------------------------------------------------------------------

    async def hear(self, pcm: bytes) -> None:
        """Every tenth of a second of sound, in order."""
        ear = self.ear
        if ear is None:
            if self.own_words and any(pcm) and not self.sound.full():
                self.sound.put_nowait("speech")
            return
        if self.playing:
            return
        if not self.more.is_set() and (ear.spoken > NAME_S or self.asked() or (ear.quiet > 3.5 and ear.spoken)):  # the last: neither recogniser nor device can tell
            self.more.set()
        if ear.feed(pcm):
            if not self.sound.full():
                self.sound.put_nowait("speech")
            self.stir()
            self.calm()
            if self.asked_model:
                self.asked_model = False
                await self.send(type="hearing")
        elif self.among_people() and ear.spoken > (TALK_S if self.greeted else TALK_S + 4):
            await self.not_mine("the talk went on")
        elif not self.asked_model and (ear.spoken >= turns.LEAST or (self.desk.signing and ear.starts)) and (ear.quiet >= EARLY_S or (self.word_at and time.monotonic() - self.word_at > NOISE_S)):
            await self.paused()

    async def paused(self) -> None:
        self.asked_model = True
        self.clock("pause")
        self.spawn(self.greet())
        self.spawn(self.at_once())
        self.spawn(self.sign_now())
        self.pause_at = self.ear.starts if self.ear else 0
        self.sentence_no += 1
        self.spawn(self.nothing_came(self.sentence_no))
        if self.live and not self.own_words:
            self.live.settle()
        if not self.sound.full():
            self.sound.put_nowait(b"")
        self.soon()
        await self.send(type="thinking")

    async def nothing_came(self, sentence: int) -> None:
        """Something was heard, but neither words nor an answer followed: never wait for ever."""
        await asyncio.sleep(NOTHING_S)
        if self.over.is_set() or self.ear is None or self.sentence_no != sentence or not self.asked_model or not self.proven.is_set():
            return
        if self.acted or self.used or self.replying or self.playing or self.busy or self.waiting_for_more or self.review:
            return
        await (self.not_mine("nothing came") if self.among_people() and self.greeted else self.lost("nothing came"))

    async def at_once(self) -> None:
        """Exactly "start", "next patient" or "we are done" needs no model."""
        if self.answers or self.review or not await self.still(PLAIN_S):
            return
        for _ in range(40):  # the words come a little after the sound, sometimes more than a second
            action = commands.plain(self.words())
            if self.acted or self.used or self.over.is_set() or self.ear.starts != self.pause_at:
                return
            if action and time.monotonic() - self.word_at > 0.25 and (action == "finish") == self.desk.recording:
                if not await asyncio.to_thread(assistant.plainly, self.desk, action):
                    return  # Scribe has to ask something, and the model has to hear the answer
                return await self.by_rules()
            await asyncio.sleep(0.06)

    async def sign_now(self) -> None:
        """"Sign it", and the yes to "Should I sign it?", are orders: no model has to understand them."""
        if self.desk.recording or not self.desk.visit or not await self.still(PLAIN_S):
            return
        for _ in range(40):
            if self.acted or self.replying or self.playing or self.over.is_set() or (self.ear and self.ear.starts != self.pause_at) or not getattr(self.link, "reads_words", False):
                return
            said = commands.signs(self.words()[self.mark :])
            if (said == "sign" or (said and self.desk.signing)) and time.monotonic() - self.word_at > 0.25 and self.link.current():
                self.ruled = self.sentence_no
                log.info("scribe by rules answer=%s", said)
                if said == "no":
                    self.acted, self.desk.signing = True, False
                    await self.clip("listening")
                    return await self.end()
                return await self.act(self.link, "rule", "sign", {})
            await asyncio.sleep(0.06)

    def asked(self) -> str:
        """What was said besides "Hey Scribe" since Scribe last spoke, as far as it is recognised."""
        words = self.words()[self.mark :]
        # The recogniser is believed before the model: a model that guesses "start" also writes that it heard it.
        return commands.after_call(words) if words.strip() else commands.after_call(self.model_heard)

    def only_called(self) -> bool:
        said = self.words()[self.mark :].strip() or self.model_heard
        return not (self.answers or (self.ear and self.ear.spoken > NAME_S)) and commands.called(said) is not None and not self.asked()

    async def greet(self, alone: bool = False) -> None:
        """"Hey Scribe" and nothing more: "Yes, doctor?". The model never hears it: given only the name, it guesses, and once in two
        times it started a visit. `alone`: the page heard no more sound after the name."""
        again = self.greeted and not alone  # "Hey Scribe" once more, while it already listens: it answers once more
        if (self.greeted and not again) or self.answers or self.review:
            return
        mark, quiet = self.ear.starts if self.ear else 0, 0.0 if alone else SPEAK_S
        for _ in range(36 if alone else 16):  # the words can take seconds on a slow line
            if self.replying or self.playing or self.acted or self.over.is_set() or self.asked() or (self.ear and self.ear.starts > max(1, mark)):
                return
            if not alone and not await self.still(quiet):
                return
            settled = time.monotonic() - self.word_at > 0.6
            if (alone and self.proven.is_set()) or (settled and self.only_called()):
                break
            quiet += 0.15
            await asyncio.sleep(0.15)
        else:
            if not self.proven.is_set() or self.asked() or self.greeted or self.playing:
                return
        if self.greeted and not again:
            return
        self.greeted = True
        if not self.proven.is_set():
            self.proven.set()
            await self.send(type="proven")
        self.forget_the_name()
        await self.clip("yes")

    def forget_the_name(self) -> None:
        """What comes now is a new sentence, and the sound of the name is not passed on."""
        self.mark, self.model_heard = len(self.words()), ""
        self.tape.clear()
        while not self.sound.empty():
            self.sound.get_nowait()

    async def still(self, seconds: float) -> bool:
        """Waits until it has been quiet for this long. False: the doctor goes on speaking."""
        ear = self.ear
        if ear is None or not ear.starts:
            return True
        if self.asked_model is False or ear.starts != self.pause_at:  # it is about words before the last ones
            return False
        mark, until = ear.starts, time.monotonic() + seconds + 1.5
        while ear.quiet < seconds and time.monotonic() < until:
            await asyncio.sleep(0.03)
            if ear.starts != mark or self.over.is_set():
                return False
        return ear.starts == mark

    # ---- the words ------------------------------------------------------------------------------

    async def on_words(self, turn: int, text: str, done: bool) -> None:
        if self.over.is_set() or not text.strip():
            return
        if self.turns.get(turn) != text:
            self.word_at = time.monotonic()
        self.turns[turn] = text
        self.note()
        if self.asked():
            self.more.set()
        if not self.proven.is_set() and commands.called(self.words()) is not None:
            self.proven.set()
            await self.send(type="proven")
        if not (self.sorry and not self.words()[self.mark :].strip()):
            self.stir()
        # After "Yes, doctor?" only the new sentence counts.
        q = commands.quick(self.words()[self.mark :] if self.greeted else self.words(), self.proven.is_set()) if not self.review else {"action": "none", "patient": {}}
        await self.send(type="heard", text=self.words()[self.mark :].strip(), action=q["action"], patient=q["patient"])
        if q["action"] == "private" and self.desk.recording and not self.acted:
            self.acted = True
            await self.clip("private")
            await self.on_page({"action": "private"})
            await self.end()
        elif done:
            self.settled.set()
            self.spawn(self.nudge(self.words()))

    async def nudge(self, said: str) -> None:
        """The rules understood, the model stays silent: do it without the model."""
        await asyncio.sleep(SLOW_S)
        if self.waiting_for_more or (self.greeted and not self.asked()) or (self.ear and self.ear.starts and self.ear.quiet < SLOW_S - 0.5):  # still speaking: the next words bring another
            return
        def silent() -> bool:
            return not (self.acted or self.used or self.spoken or self.replying or self.review or self.over.is_set()) and said == self.words()
        if silent() and commands.quick(said, self.proven.is_set())["action"] == "none" and self.proven.is_set():
            await asyncio.sleep(WAIT_S)  # nothing the rules could do: "One moment" was said, and the answer may still come
        if silent():
            if self.proven.is_set() and self.own_words and not self.sorry and not self.only_called() and commands.quick(said)["action"] == "none":
                return await (self.not_mine("no answer") if self.among_people() and self.greeted else self.lost("no answer in time"))
            await self.by_rules()

    async def by_rules(self) -> None:
        q = commands.quick(self.words(), self.proven.is_set())
        if self.acted or self.over.is_set():
            return
        if q["action"] == "none":
            if not self.proven.is_set():
                return await self.end()
            if self.only_called():
                if not self.greeted:
                    self.greeted = True
                    await self.clip("yes")
                return
            await self.aloud(BUSY)
            return await self.end()
        self.acted = self.ruling = True
        name = {"start": "start_visit", "next": "next_patient", "finish": "finish_visit", "private": "go_private"}[q["action"]]
        log.info("scribe by rules action=%s", name)
        result = await asyncio.to_thread(assistant.request, self.desk, name, q["patient"])
        soon = "screen" in result and name in SAID_FIRST and "say" not in result
        if soon:
            await self.clip(assistant.SILENT[name])
        if "screen" in result:
            result = await self.on_page(result["screen"])
        if not result.get("done", True) and result.get("why"):
            await self.aloud(result["why"])
        elif result.get("done", True) and not soon:
            await self.clip(assistant.SILENT[name])
        await self.end()

    async def aloud(self, text: str) -> None:
        """Read by the computer's own voice."""
        self.calm()
        await self.send(type="read", text=text)

    # ---- the page -------------------------------------------------------------------------------

    async def on_page(self, action: dict) -> dict:
        """The page does it with the same code as its buttons, and says how it went."""
        self.count += 1
        n, self.waiting[self.count] = self.count, asyncio.get_running_loop().create_future()
        await self.send(type="do", id=n, **action)
        try:
            did = await asyncio.wait_for(self.waiting[n], 25)
        except TimeoutError:
            return {"done": False, "why": "The page did not answer."}
        self.desk.recording = bool(did.get("recording", self.desk.recording))
        return {"done": bool(did.get("ok")), **({"why": str(did["why"])[:200]} if did.get("why") else {})}

    async def whose(self) -> bool:
        """The page saves what was typed and compares the voice. False only if it is clearly not the doctor's; without an answer, signing goes on."""
        self.count += 1
        n, self.waiting[self.count] = self.count, asyncio.get_running_loop().create_future()
        await self.send(type="whose", id=n)
        try:
            return (await asyncio.wait_for(self.waiting[n], WHOSE_S)).get("ok") is not False
        except TimeoutError:
            self.waiting.pop(n, None)
            return True

    def on_message(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "did" and (f := self.waiting.pop(message.get("id"), None)) and not f.done():
            f.set_result(message)
        elif kind == "played":
            self.playing = False
            if message.get("clip") != "moment":  # after "One moment" the same sentence still waits for its answer
                self.asked_model = False
                self.sentence_no += 1
            self.word_at = 0.0  # the old words say nothing about the answer that comes now
            if self.ear:
                self.ear.reset()
            if self.over.is_set() or self.busy or self.waiting_for_more or self.replying:
                return
            if message.get("clip"):
                if message["clip"] == "yes":
                    self.mark, self.model_heard = len(self.words()), ""
                    self.more.set()
                if message["clip"] != "moment":
                    self.rest(MORE_S)
            elif self.spoken:
                # During a visit only its own question keeps it listening: the patient's next words are not for Scribe.
                self.rest(ANSWER_S if message.get("asking") else 0.2 if self.desk.recording else MORE_S)
        elif kind == "sure":  # two listeners on the device agree that it was "Hey Scribe"
            self.proven.set()
        elif kind == "alone":
            self.spawn(self.greet(alone=True))
        elif kind == "quiet" and self.ear is None and self.live and not self.sound.full():
            self.live.settle()
            self.sound.put_nowait(b"")
        elif kind == "begin" and not self.begun.is_set():
            self.voice, self.language = str(message.get("voice") or "")[:10], re.sub(r"[^A-Za-z ]", "", str(message.get("language") or ""))[:20]
            self.desk.visit, self.desk.recording = str(message.get("visit") or "")[:40], message.get("recording") is True
            if message.get("sure") is True:
                self.proven.set()
                self.more.set()
            self.begun.set()

    async def from_page(self, live: LiveText) -> None:
        total = 0
        while True:
            m = await self.ws.receive()
            if m["type"] == "websocket.disconnect":
                raise Ended
            if (pcm := m.get("bytes")) and self.begun.is_set():
                total += len(pcm)
                if len(pcm) > SAMPLE_RATE * 4 or total > SAMPLE_RATE * 2 * (LONGEST_S + 10):
                    raise Ended
                if not self.own_words:
                    live.feed(pcm)
                self.tape.append(pcm)
                if not self.sound.full():
                    self.sound.put_nowait(pcm)
                await self.hear(pcm)
            elif m.get("text"):
                try:
                    body = json.loads(m["text"])
                except ValueError:
                    continue
                if isinstance(body, dict):
                    self.on_message(body)

    # ---- the voice model ------------------------------------------------------------------------

    async def converse(self) -> None:
        """Sarvam first, then Gemini. The second gets what was already heard, so nothing has to be said twice."""
        for n, name in enumerate(agent.order()):
            self.own_words = name == "sarvam"
            try:
                hints = await asyncio.to_thread(assistant.hints, self.desk) if self.own_words else []
                async with agent.connect(assistant.SYSTEM, assistant.TOOLS, name, hints) as link:
                    link.allowed = lambda: assistant.allowed(self.desk)
                    self.link = link
                    await self.begun.wait()
                    manner = {"less": " Speak only to ask a question or report a problem."}.get(self.voice, "")
                    tongue = f" Speak {self.language} unless the doctor clearly uses another language." if self.language else ""
                    await link.context(f"[APP]{manner}{tongue}{await asyncio.to_thread(assistant.situation, self.desk)}")
                    if n:
                        await self.hand_over(link)
                    self.spawn(self.pour(link))
                    if self.review and not self.answers and not await self.open_review(link):
                        return
                    return await self.follow(link)
            except agent.AgentUnavailable as exc:
                log.warning("voice provider failed provider=%s %s", name, exc)
                agent.rest(name)
                if self.over.is_set():
                    return
                if not self.begun.is_set():  # only made ready: the page connects again when it is needed
                    return await self.end()
        self.own_words = False
        self.calm()
        if self.review:
            await self.review_by_rules()
        elif not self.acted and not self.spoken:
            try:
                await asyncio.wait_for(self.settled.wait(), 6)
            except TimeoutError:
                pass
            await self.by_rules()
        else:
            await self.end()

    async def hand_over(self, link) -> None:
        self.more.set()
        self.replying = self.waiting_for_more = False
        log.info("scribe goes on with the backup voice")
        if self.asked():
            await link.tell(f"[APP] The doctor said: “{self.words()[self.mark :].strip()}”. Do or answer that now.")
        else:  # the words were lost with the first provider: it hears the sound again
            for pcm in list(self.tape):
                if self.live:
                    self.live.feed(pcm)
                if not self.sound.full():
                    self.sound.put_nowait(pcm)
            if self.asked_model and not self.sound.full():
                self.sound.put_nowait(b"")

    async def pour(self, link) -> None:
        try:
            if not link.reads_words:  # this model takes in the sound itself, so it must not get the name alone
                await self.more.wait()
            while True:
                pcm = await self.sound.get()
                await (link.begin() if pcm == "speech" else link.hear(pcm) if pcm else link.flush())
        except agent.BROKEN:
            pass

    async def written(self) -> str:
        for _ in range(120):
            ready, message = await asyncio.to_thread(assistant.review, self.desk)
            if ready:
                return message
            await asyncio.sleep(0.5)
        return ""

    async def open_review(self, link) -> bool:
        """After the visit: wait until the prescription is written, then let Scribe begin."""
        message = await self.written()
        if not message:
            await self.end()
            return False
        await self.send(type="changed")
        self.used = True
        await link.tell(f"{message} (Speak {self.language or 'English'}.)")
        return True

    async def once_rewritten(self, link) -> None:
        """Two patients were separated and the page is written again: come back to it without being asked."""
        self.busy = True
        try:
            if message := await self.written():
                await self.send(type="changed")
                while self.playing or self.replying:
                    await asyncio.sleep(0.2)
                self.used = self.review = True
                self.stir()
                await link.tell(message)
        except agent.BROKEN:
            await self.end()
        finally:
            self.busy = False

    async def review_by_rules(self) -> None:
        if await self.written():
            await self.aloud("The prescription is ready." + (" The name, age or sex is missing." if self.desk.asked == "details" else " Something needs you on the screen." if self.desk.asked else ""))
        await self.end()

    async def follow(self, link) -> None:
        said, called, room, held = "", False, None, []  # held: sound of a reply that used nothing from the app, until it is checked
        stale = False  # the doctor went on speaking: what was prepared for the first half is not wanted
        broken = False  # the model broke off: the end of that turn means nothing
        async for kind, value in link.events():
            if self.over.is_set():
                return
            if kind == "words":
                await self.on_words(*value)
                continue
            if kind == "read":
                await self.aloud(value)
                continue
            if kind == "heard":
                self.model_heard = f"{self.model_heard} {value}".strip()
                self.note()
                if not self.proven.is_set() and commands.called(self.model_heard) is not None:
                    self.proven.set()
                    await self.send(type="proven")
                continue
            if kind in ("call", "audio", "said") and not stale:
                broken = False
            if kind == "call":
                self.clock("decided")
                quiet = await self.still(assistant.patience(value[1], value[2]))
                if self.ruled == self.sentence_no:
                    continue  # carried out already: what Scribe says about it is on its way
                if stale or not quiet or not link.current(value[0]):
                    stale = True
                    link.drop()
                    log.info("scribe waited: the doctor went on speaking")
                    continue
                called = True
                link.accept()
                await self.act(link, *value)
            elif kind in ("audio", "said") and not self.replying and (stale or not await self.still(0 if self.review and not self.asked_model else SPEAK_S) or self.only_called() or not link.current()):
                stale = True
                link.drop()
            elif kind == "audio":
                if not self.proven.is_set():
                    await self.prove()
                self.stir()
                self.calm()
                link.accept()
                self.replying, self.waiting_for_more = True, False
                if room is not None:  # the sentence is over: let its last sounds through, nothing more
                    if room <= 0:
                        continue
                    room -= len(value)
                if not self.used:
                    held.append(value)
                    continue
                await self.sound_out(value)
            elif kind == "said":
                self.replying, self.waiting_for_more = True, False
                value = re.sub(r"<[^>]*>|\{[^}]*\}|\[[a-z ]+\]", "", value)  # "<no speech>" is not something to say
                if room is not None or not value:
                    continue
                said += value
                limit = LONGEST_REPLY + (len(self.desk.to_read[1].split()) if self.desk.to_read else 0)
                if "?" in said:  # after its question Scribe waits; models sometimes ramble on
                    said, room = said[: said.index("?") + 1], 48_000 * 2
                elif len(said.split()) > limit:
                    log.warning("cut a reply that went on and on")
                    said, room = " ".join(said.split()[:limit]), 0
                self.desk.said = said
                if self.proven.is_set() and self.used:
                    await self.send(type="said", text=said.strip())
                if re.search(r"[\s.,!?]$", said) and said and (odd := await asyncio.to_thread(assistant.strangers, said, self.desk)):
                    log.warning("stopped: Scribe named %d medicine(s) nobody mentioned", len(odd))
                    await self.send(type="hush")
                    await self.aloud("Choosing a medicine is for you to decide, doctor.")
                    return await self.end()
            elif kind == "interrupted":
                stale, broken = False, True
                if self.replying:
                    await self.send(type="hush")
                    self.playing = False
                said, room, held, self.replying = "", None, [], False
            elif kind == "cancelled":
                stale, broken = False, True
            elif kind == "turn":
                if stale or broken:
                    said, room, held, self.replying, stale, broken = "", None, [], False, False, False
                    continue
                if said.strip() and not self.used:
                    if await asyncio.to_thread(assistant.off_limits, said, self.desk.everything):
                        log.warning("held back a reply that was not about the app")
                        await self.aloud(ONLY_APP)
                        return await self.end()
                    await self.send(type="said", text=said.strip())
                    for piece in held:
                        await self.sound_out(piece)
                held, room, self.replying = [], None, False
                if self.waiting_for_more:
                    pass  # nothing to say yet
                elif said.strip() or not called:
                    await self.sentence(said)
                    said = ""
                else:
                    self.spawn(self.at_least())  # it may still speak about what it did
                called = False

    async def sound_out(self, pcm: bytes) -> None:
        self.clock("sound")
        self.spoken = self.playing = True
        async with self.lock:
            if not self.over.is_set():
                await self.ws.send_bytes(pcm)

    async def sentence(self, said: str) -> None:
        """Scribe has stopped speaking."""
        if self.desk.to_read is not None and await asyncio.to_thread(assistant.spoke, self.desk) and not re.search(r"(?i)\bsign it( anyway)?\W*$", said.strip()):
            await self.clip("sign")  # it was read, but the question is missing
        asking = bool(re.search(r"[?？]\s*$", said.strip())) or bool(self.desk.asked) or self.desk.to_read is not None
        if self.desk.to_read is not None and not await asyncio.to_thread(assistant.spoke, self.desk):
            await self.send(type="hush")
            await self.aloud(f"{assistant.read_exactly(self.desk)} {self.desk.question}")
        self.mark, self.model_heard, self.desk.heard, self.desk.actions = len(self.words()), "", "", 0
        self.tape.clear()
        self.desk.said, self.used = "", self.review
        if said.strip():
            self.answers += 1
            self.acted = False
            asking = asking or self.desk.signing
            await self.send(type="turn", asking=asking, listen=asking or not self.desk.recording)
        elif not self.spoken and not self.acted:
            await self.lost("the model said nothing")
        elif self.acted and not self.spoken:
            await self.clip("listening")

    async def prove(self) -> None:
        try:
            await asyncio.wait_for(self.proven.wait(), 2.5)
        except TimeoutError:
            log.info("scribe ended: nobody said its name")
            await self.end()
            raise Ended from None

    async def act(self, link, call_id: str, name: str, args: dict) -> None:
        await self.prove()
        if name not in ("wait_for_more", "stop_talking") and not self.review and not await self.really_asked():
            log.info("scribe refused action=%s: nothing but its name was heard", name)
            return await self.greet() if not self.greeted else self.rest(MORE_S)
        if name == "wait_for_more":
            self.calm()
            self.waiting_for_more = True
            log.info("scribe waits for the rest of the sentence")
            self.spawn(self.or_ask(link, call_id))
            return
        self.waiting_for_more = False
        if self.acted and name in assistant.SILENT:
            return None if self.ruling else await self.end()  # the rules are doing it at this moment
        if name == "stop_talking":
            return await (self.not_mine("not meant for it") if self.among_people() else self.lost("not meant for it"))
        if name == "set_patient" and self.among_people() and self.greeted and OWN.search(self.words()[self.mark :]):
            return await self.not_mine("a patient introduced themselves")
        if name not in ("look_up", "read_back"):
            self.acted = True
        if name in ("set_patient", "start_visit", "next_patient", "change_prescription", "answer_question", "sign"):
            for _ in range(12):  # the last words may still be on their way to the recogniser
                if self.settled.is_set():
                    break
                await asyncio.sleep(0.03)
        self.note()
        if name == "sign" and not await self.whose():
            return await self.somebody_else(link)
        self.used = True
        self.clock("action")
        self.soon()
        result = await asyncio.to_thread(assistant.request, self.desk, name, args)
        log.info("scribe action=%s ok=%s %s", name, "screen" in result or result.get("done", True), result.pop("kind", ""))  # never what was said
        asks = "say" in result  # not only done, but something to say about it: who is the new patient?
        if screen := result.pop("screen", None):
            if name in SAID_FIRST and not asks:
                await self.clip(assistant.SILENT[name])  # at once, and before the microphone belongs to the visit
            outcome = await self.on_page(screen)
            result = {**result, **outcome} if name != "sign" else result
            if screen["action"] == "home" and result.get("done"):
                self.desk.visit, self.desk.asked, self.desk.signing = "", "", False
        if result.get("changed"):
            await self.send(type="changed")
        if name in assistant.SILENT and result.get("done", True) and not asks:
            if name not in SAID_FIRST:
                await self.clip(assistant.SILENT[name])
            return await self.end()
        if result.pop("rewriting", False):
            self.spawn(self.once_rewritten(link))
        if name == "open_patient" and result.get("done"):
            self.desk.asked, self.desk.signing = "", False
        await link.result(call_id, name, result)

    async def somebody_else(self, link) -> None:
        """The page is certain that the patient said it: nothing is signed or spoken, and the doctor's answer is still awaited."""
        log.info("scribe did not sign: it was another voice")
        if not getattr(link, "reads_words", False):
            return await self.end("another voice")
        link.accept()
        await link.context("[APP] The last words were spoken by the patient, not by the doctor. They mean nothing for you.")
        self.forget_the_name()
        self.acted = False
        self.calm()
        await self.send(type="hearing")
        self.rest(ANSWER_S)

    async def at_least(self) -> None:
        """Something was done and Scribe does not mention it: "All right"."""
        self.rest(MORE_S + 2)
        heard = self.answers
        await asyncio.sleep(2.0)
        if not (self.replying or self.playing or self.busy or self.over.is_set()) and heard == self.answers:
            await self.clip("listening")

    async def really_asked(self) -> bool:
        """The model may only act on words that were heard besides "Hey Scribe". They can arrive a moment after its answer."""
        for _ in range(40):
            if self.asked() or self.answers:
                return True
            if self.over.is_set():
                return False
            await asyncio.sleep(0.05)
        return False

    async def or_ask(self, link, call_id: str) -> None:
        """Nobody finished the sentence: ask for the rest."""
        if await self.still(THINK_S) and self.waiting_for_more and not self.over.is_set():
            only_name = not commands.after_call(self.words()[self.mark :] or self.model_heard)
            if only_name:  # answered with "Yes, doctor?" already
                self.waiting_for_more = False
                return self.rest(MORE_S + 3)
            self.rest(ANSWER_S)  # whatever happens now, it does not hang
            self.used = True
            self.waiting_for_more = False
            try:
                await link.result(call_id, "wait_for_more", {"done": False, "why": "The doctor has not gone on.", "next": "Ask in a few words for the part that is missing."})
            except agent.AgentUnavailable:
                await self.end()

    async def unproven(self) -> None:
        await self.begun.wait()
        await asyncio.sleep(UNPROVEN_S)
        if self.ear and self.ear.starts == 1 and self.ear.quiet < EARLY_S:  # still the first sentence: its words come when it ends
            await asyncio.sleep(3)
        if not self.proven.is_set():
            await self.end("nobody said its name", mine=False)


_spares: set[int] = set()


async def scribe(ws: WebSocket) -> None:
    """`spare`: the page connects before it is needed. No sound is accepted until it says `begin`."""
    tenant = await asyncio.to_thread(auth.read, ws.cookies.get(auth.COOKIE))
    if not tenant or not _same_origin(ws):
        await ws.close(code=4401)
        return
    q = ws.query_params
    spare = q.get("spare") == "1"
    desk = Desk(tenant, visit=q.get("visit", "")[:40], recording=q.get("recording") == "1")
    try:
        auth.limit("command:" + tenant, 40, 60)
        if desk.visit:
            await asyncio.to_thread(_owned, tenant, desk.visit)
    except (visits.ApiError, HTTPException):
        await ws.close(code=4429)
        return
    if spare and (agent.order()[0] == "sarvam" or len(_spares) >= get_settings().spare_connections):  # Sarvam connects quickly enough
        await ws.close(code=4430)
        return
    await ws.accept()
    talk = Talk(ws, desk, sure=q.get("sure") == "1", review=q.get("review") == "1" and bool(desk.visit), voice=q.get("voice", ""), language=re.sub(r"[^A-Za-z ]", "", q.get("language", ""))[:20])
    if not spare:
        talk.begun.set()

    async def nothing() -> None:
        talk.settled.set()
    live = talk.live = LiveText(talk.on_words, nothing, commands.HINTS)
    jobs = [asyncio.create_task(talk.from_page(live)), asyncio.create_task(talk.converse()), asyncio.create_task(talk.over.wait())]
    talk.spawn(talk.unproven())
    try:
        if spare:
            _spares.add(id(talk))
            begun = asyncio.create_task(talk.begun.wait())
            jobs.append(begun)
            await asyncio.wait(jobs, timeout=SPARE_S, return_when=asyncio.FIRST_COMPLETED)
            jobs.remove(begun)
            begun.cancel()
            _spares.discard(id(talk))
            if not talk.begun.is_set():
                return
            if desk.visit:
                await asyncio.to_thread(_owned, tenant, desk.visit)
        async with asyncio.timeout(LONGEST_S):
            while True:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    if job.exception() is not None or job is not jobs[1]:
                        job.result()
                        return
                if jobs[1] in done:  # the model is finished; the page may still be reading or waiting for an answer
                    jobs.pop(1)
    except (Ended, WebSocketDisconnect, TimeoutError, RuntimeError, visits.ApiError):
        pass
    finally:
        _spares.discard(id(talk))
        for job in [*jobs, *talk.tasks]:
            job.cancel()
        live.close()
        try:
            if not talk.over.is_set():
                await ws.send_json({"type": "end"})
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):  # the page has gone already
            pass


def _owned(tenant: str, visit_id: str) -> None:
    with transaction() as db:
        visits.load(db, tenant, visit_id)

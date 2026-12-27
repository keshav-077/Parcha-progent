"""One conversation with Scribe over a socket: the doctor's voice in, Scribe's voice and the page's actions out.

Two listeners run side by side. The live recogniser shows the words, proves that "Hey Scribe" was really said, and is what
every name and number is checked against. The voice model understands and answers. If it cannot be reached, fixed rules
still start, finish, call the next patient and go private. "Go private" never waits for a model.
"""
import asyncio
import json
import logging
import re

from fastapi import WebSocket, WebSocketDisconnect

from app.api import auth, visits
from app.api.live import _same_origin
from app.audio import assistant, commands
from app.audio.assistant import Desk
from app.config import SAMPLE_RATE
from app.db.core import transaction
from app.providers import agent
from app.providers.live import LiveText

log = logging.getLogger("parcha.talk")
ANSWER_S = 8.0  # after a question, no "Hey Scribe" is needed for this long
LONGEST_S = 120.0
UNPROVEN_S = 7.0  # the device woke, but nobody said "Hey Scribe"
SLOW_S = 3.5  # the model has not reacted to words the rules understand
LONGEST_REPLY = 30  # words; the read-back may be longer
ONLY_APP = "I can only help with the clinic app. Medical decisions are yours, doctor."
BUSY = "The voice service is busy. You can say start, finish, next patient, or go private."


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
        self.used = review  # an app action or fact stands behind what Scribe says
        self.replying = False
        self.spoken = False  # Scribe is speaking, or has just spoken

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

    async def end(self) -> None:
        if not self.over.is_set():
            await self.send(type="end")
            self.over.set()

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

    # ---- the words ------------------------------------------------------------------------------

    async def on_words(self, turn: int, text: str, done: bool) -> None:
        if self.over.is_set() or not text.strip():
            return
        self.turns[turn] = text
        self.note()
        if not self.proven.is_set() and commands.called(self.words()) is not None:
            self.proven.set()
            await self.send(type="proven")
        self.stir()
        q = commands.quick(self.words(), self.proven.is_set()) if not self.review else {"action": "none", "patient": {}}
        await self.send(type="heard", text=self.words()[self.mark :].strip(), action=q["action"], patient=q["patient"])
        if q["action"] == "private" and self.desk.recording and not self.acted:
            self.acted = True
            await self.on_page({"action": "private"})
            await self.end()
        elif done:
            self.settled.set()
            self.spawn(self.nudge(self.words()))

    async def nudge(self, said: str) -> None:
        """The rules understood, the model stays silent: do it without the model."""
        await asyncio.sleep(SLOW_S)
        if not (self.acted or self.used or self.spoken or self.replying or self.review) and said == self.words():
            await self.by_rules()

    async def by_rules(self) -> None:
        q = commands.quick(self.words(), self.proven.is_set())
        if self.acted or self.over.is_set():
            return
        if q["action"] == "none":
            if not self.proven.is_set():
                return await self.end()
            await self.aloud(BUSY)
            return await self.end()
        self.acted = True
        name = {"start": "start_visit", "next": "next_patient", "finish": "finish_visit", "private": "go_private"}[q["action"]]
        result = await asyncio.to_thread(assistant.request, self.desk, name, q["patient"])
        if "screen" in result:
            result = await self.on_page(result["screen"])
        if not result.get("done", True) and result.get("why"):
            await self.aloud(result["why"])
        await self.end()

    async def aloud(self, text: str) -> None:
        """Read by the computer's own voice."""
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

    def on_message(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "did" and (f := self.waiting.pop(message.get("id"), None)) and not f.done():
            f.set_result(message)
        elif kind == "played" and self.spoken:
            self.rest(ANSWER_S if message.get("asking") else 0.2)
        elif kind == "quiet" and self.live and not self.sound.full():
            self.live.settle()
            self.sound.put_nowait(b"")

    async def from_page(self, live: LiveText) -> None:
        total = 0
        while True:
            m = await self.ws.receive()
            if m["type"] == "websocket.disconnect":
                raise Ended
            if pcm := m.get("bytes"):
                total += len(pcm)
                if len(pcm) > SAMPLE_RATE * 4 or total > SAMPLE_RATE * 2 * (LONGEST_S + 10):
                    raise Ended
                live.feed(pcm)
                if not self.sound.full():
                    self.sound.put_nowait(pcm)
            elif m.get("text"):
                try:
                    body = json.loads(m["text"])
                except ValueError:
                    continue
                if isinstance(body, dict):
                    self.on_message(body)

    # ---- the voice model ------------------------------------------------------------------------

    async def converse(self) -> None:
        manner = {"less": " Speak only to ask a question or report a problem.", "off": ""}.get(self.voice, "")
        tongue = f" Speak {self.language} unless the doctor clearly uses another language." if self.language else ""
        system = assistant.SYSTEM + manner + tongue + await asyncio.to_thread(assistant.situation, self.desk)
        try:
            async with agent.connect(system, assistant.TOOLS) as link:
                self.spawn(self.pour(link))
                if self.review and not await self.open_review(link):
                    return
                await self.follow(link)
        except agent.AgentUnavailable as exc:
            log.warning("conversation without a voice model: %s", exc)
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

    async def pour(self, link) -> None:
        try:
            while True:
                pcm = await self.sound.get()
                await (link.hear(pcm) if pcm else link.flush())
        except agent.AgentUnavailable:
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
        await link.tell(f"{message} (Speak {self.language or 'English'}.)")
        return True

    async def review_by_rules(self) -> None:
        if await self.written():
            await self.aloud("The prescription is ready." + (" The name, age or sex is missing." if self.desk.asked == "details" else " Something needs you on the screen." if self.desk.asked else ""))
        await self.end()

    async def follow(self, link) -> None:
        said, called, room, held = "", False, None, []  # held: sound of a reply that used nothing from the app, until it is checked
        async for kind, value in link.events():
            if self.over.is_set():
                return
            if kind == "heard":
                self.model_heard = f"{self.model_heard} {value}".strip()
                self.note()
            elif kind == "call":
                called = True
                await self.act(link, *value)
            elif kind == "audio":
                if not self.proven.is_set():
                    await self.prove()
                self.stir()
                self.replying = True
                if room is not None:  # the sentence is over: let its last sounds through, nothing more
                    if room <= 0:
                        continue
                    room -= len(value)
                if not self.used:
                    held.append(value)
                    continue
                await self.sound_out(value)
            elif kind == "said":
                self.replying = True
                if room is not None:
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
                await self.send(type="hush")
            elif kind == "turn":
                if said.strip() and not self.used:
                    if await asyncio.to_thread(assistant.off_limits, said, self.desk.everything):
                        log.warning("held back a reply that was not about the app")
                        await self.aloud(ONLY_APP)
                        return await self.end()
                    await self.send(type="said", text=said.strip())
                    for piece in held:
                        await self.sound_out(piece)
                held, room, self.replying = [], None, False
                if said.strip() or not called:
                    await self.sentence(said)
                    said = ""
                else:
                    self.rest(5)  # it may still speak about what it did; if not, that was all
                called = False

    async def sound_out(self, pcm: bytes) -> None:
        self.spoken = True
        async with self.lock:
            if not self.over.is_set():
                await self.ws.send_bytes(pcm)

    async def sentence(self, said: str) -> None:
        """Scribe has stopped speaking."""
        asking = bool(re.search(r"[?？]\s*$", said.strip())) or bool(self.desk.asked) or self.desk.to_read is not None
        if self.desk.to_read is not None and not await asyncio.to_thread(assistant.spoke, self.desk):
            await self.send(type="hush")
            await self.aloud(assistant.read_exactly(self.desk) + " Sign it?")
        self.mark, self.model_heard, self.desk.heard, self.desk.actions = len(self.words()), "", "", 0
        self.desk.said, self.used = "", self.review
        if said.strip():
            await self.send(type="turn", asking=asking or self.desk.read >= 0)
        elif not self.spoken and not self.acted:
            await self.end()  # it decided the words were not for it

    async def prove(self) -> None:
        try:
            await asyncio.wait_for(self.proven.wait(), 2.5)
        except TimeoutError:
            await self.end()
            raise Ended from None

    async def act(self, link, call_id: str, name: str, args: dict) -> None:
        await self.prove()
        if self.acted and name in assistant.SILENT:
            return await self.end()
        if name not in ("look_up", "read_back"):
            self.acted = True
        if name in ("set_patient", "start_visit", "next_patient", "change_prescription", "answer_question", "sign"):
            await asyncio.sleep(0.35)  # the last words may still be on their way to the recogniser
        self.note()
        self.used = True
        result = await asyncio.to_thread(assistant.request, self.desk, name, args)
        log.info("scribe action=%s ok=%s", name, "screen" in result or result.get("done", True))  # never what was said
        if screen := result.pop("screen", None):
            outcome = await self.on_page(screen)
            result = {**result, **outcome} if name != "sign" else result
        if result.get("changed"):
            await self.send(type="changed")
        if name in assistant.SILENT and result.get("done", True):
            return await self.end()
        if name == "open_patient" and result.get("done"):
            self.desk.asked, self.desk.read = "", -1
        await link.result(call_id, name, result)

    async def unproven(self) -> None:
        await asyncio.sleep(UNPROVEN_S)
        if not self.proven.is_set():
            await self.end()


async def scribe(ws: WebSocket) -> None:
    tenant = await asyncio.to_thread(auth.read, ws.cookies.get(auth.COOKIE))
    if not tenant or not _same_origin(ws):
        await ws.close(code=4401)
        return
    q = ws.query_params
    desk = Desk(tenant, visit=q.get("visit", "")[:40], recording=q.get("recording") == "1")
    try:
        auth.limit("command:" + tenant, 40, 60)
        if desk.visit:
            await asyncio.to_thread(_owned, tenant, desk.visit)
    except visits.ApiError:
        await ws.close(code=4429)
        return
    await ws.accept()
    talk = Talk(ws, desk, sure=q.get("sure") == "1", review=q.get("review") == "1" and bool(desk.visit), voice=q.get("voice", ""), language=re.sub(r"[^A-Za-z ]", "", q.get("language", ""))[:20])

    async def nothing() -> None:
        talk.settled.set()
    live = talk.live = LiveText(talk.on_words, nothing, commands.HINTS)
    jobs = [asyncio.create_task(talk.from_page(live)), asyncio.create_task(talk.converse()), asyncio.create_task(talk.over.wait())]
    talk.spawn(talk.unproven())
    try:
        async with asyncio.timeout(LONGEST_S):
            while True:
                done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    if job.exception() is not None or job is not jobs[1]:
                        job.result()
                        return
                if jobs[1] in done:  # the model is finished; the page may still be reading or waiting for an answer
                    jobs.pop(1)
    except (Ended, WebSocketDisconnect, TimeoutError, RuntimeError):
        pass
    finally:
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

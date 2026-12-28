"""One spoken conversation in three steps: Saaras hears, Sarvam 105B decides, Bulbul speaks.

It gives the same events as the live voice model in agent.py, so the conversation does not know which one it has. The
difference that matters: the model that decides gets text, and only when something besides "Hey Scribe" was said.
"""
import asyncio
import base64
import json
import logging
import re
import uuid
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlencode

import httpx
import websockets

from app.audio import assistant, commands
from app.config import get_settings

log = logging.getLogger("parcha.sarvam")
HOST = "api.sarvam.ai"
DECIDE_S, SPEAK_S = 6.0, 4.0  # longer than this and the backup is quicker
AGAIN_S = 1.8  # most answers take under a second; after this long the same question is asked once more, and the first answer counts
STYLE = """
- Your answer is spoken: plain words only, no lists, no symbols, no emoji. Write numbers as digits, and every language in its own script; medicine names in English letters.
- If the doctor corrects themselves ("650, no, 500"), only the last value counts.
- Do only what the doctor asked for. Never start, change, sign or delete anything on your own idea."""
# One warm voice, and its nearest relatives where that voice does not speak the language.
VOICES = {"en-IN": "sanchita_en_companion", "hi-IN": "sanchita_hi_assistant", "te-IN": "sravani_te_companion", "ta-IN": "thenmozhi_ta_customer", "kn-IN": "sahana_kn_customer",
          "ml-IN": "anagha_ml_companion", "mr-IN": "ishita_mr_conversational", "bn-IN": "roopa_bn_conversational", "gu-IN": "pooja_gu_customer"}
SCRIPTS = [("te-IN", "\u0c00-\u0c7f"), ("ta-IN", "\u0b80-\u0bff"), ("kn-IN", "\u0c80-\u0cff"), ("ml-IN", "\u0d00-\u0d7f"), ("bn-IN", "\u0980-\u09ff"), ("gu-IN", "\u0a80-\u0aff"), ("hi-IN", "\u0900-\u097f")]


class Failed(Exception):
    pass


def language(text: str) -> str:
    """By the letters: most of them in one Indian script, else Indian English."""
    counts = {code: len(re.findall(f"[{letters}]", text)) for code, letters in SCRIPTS}
    best = max(counts, key=counts.get)
    return best if counts[best] >= 3 else "en-IN"


def functions(tools: list[dict]) -> list[dict]:
    """The same list of actions, in the words of an OpenAI-style interface."""
    def plain(x):
        if isinstance(x, dict):
            return {k: (v.lower() if k == "type" and isinstance(v, str) else plain(v)) for k, v in x.items() if k != "behavior"}
        return [plain(v) for v in x] if isinstance(x, list) else x
    return [{"type": "function", "function": plain({k: t[k] for k in ("name", "description", "parameters")})} for t in tools]


class Link:
    reads_words = True  # it brings its own live words

    def __init__(self, ears, http: httpx.AsyncClient, system: str, tools: list[dict]):
        self.ears, self.http, self.tools = ears, http, tools
        self.allowed: Callable[[], set[str]] | None = None  # the actions that fit the moment
        self.messages: list[dict] = [{"role": "system", "content": system + STYLE}]
        self.queue: asyncio.Queue = asyncio.Queue()
        self.open = False  # an utterance is being heard
        self.before: deque[bytes] = deque(maxlen=6)
        self.hearing = False  # and its words are not all here yet
        self.dropped = False  # the last answer was not used, because the doctor went on
        self.turn = 0
        self.pending = ""  # what was said and not yet acted on
        self.job: asyncio.Task | None = None
        self.offered: dict | None = None  # the model's request, until it is carried out or dropped
        self.answered = ""  # the model's words, until they are really spoken
        self.mouth = None
        self.session = uuid.uuid4().hex

    # ---- in ----------------------------------------------------------------------------------------

    async def _tell_ears(self, body: dict) -> None:
        try:
            await self.ears.send(json.dumps(body))
        except websockets.ConnectionClosed as exc:
            raise Failed(f"ears {exc}"[:120]) from None

    async def begin(self) -> None:
        """Somebody has started to speak: an utterance opens, with the half second before it."""
        if not self.open:
            self.open = self.hearing = True
            await self._tell_ears({"event": "speech_start"})
            for pcm in self.before:
                await self._tell_ears({"event": "audio_input", "audio": base64.b64encode(pcm).decode()})
            self.before.clear()

    async def hear(self, pcm: bytes) -> None:
        if not self.open:  # the room between two sentences is neither sent nor paid for
            self.before.append(pcm)
            return
        await self._tell_ears({"event": "audio_input", "audio": base64.b64encode(pcm).decode()})

    async def flush(self) -> None:
        if self.open:
            self.open = False
            await self._tell_ears({"event": "speech_end"})

    async def context(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    async def tell(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})
        self._start(self._decide(first=False))

    async def result(self, call_id: str, name: str, body: dict) -> None:
        call, self.offered = self.offered, None
        self.accept()
        self.messages += [{"role": "assistant", "content": None, "tool_calls": [call or {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}]},
                          {"role": "tool", "tool_call_id": call_id, "content": json.dumps(body, ensure_ascii=False)}]
        ready = f"{body['read_exactly']} {body.get('question') or assistant.TO_SIGN}" if body.get("read_exactly") else ""
        if not ready and body.get("done") and body.get("say") and not body.get("next") and language(self.messages[-3]["content"] or "" if len(self.messages) > 3 else "") == "en-IN":
            ready = str(body["say"])  # already in words: no need to ask the model again
        self._start(self._speak(ready, keep=True) if ready else self._decide(first=False, spare=str(body.get("say") or body.get("why") or "")))

    def current(self, call_id: str = "") -> bool:
        """Does it answer everything that was said? "4 5 6" is not acted on while "7 8" is still being recognised."""
        return not self.hearing and (not call_id or (self.offered or {}).get("id", "call") == call_id)

    def drop(self) -> None:
        self.dropped = True

    def accept(self) -> None:
        """What was prepared is being used: the doctor's words now belong to the past."""
        if self.pending:
            self.messages.append({"role": "user", "content": self.pending})
            self.pending = ""
        if self.answered:
            self.messages.append({"role": "assistant", "content": self.answered})
            self.answered = ""

    # ---- the three steps -----------------------------------------------------------------------------

    def _start(self, job) -> None:
        if self.job is not None and not self.job.done():
            self.job.cancel()
        self.job = asyncio.create_task(self._guard(job))

    async def _guard(self, job) -> None:
        try:
            await job
        except (Failed, httpx.HTTPError, websockets.WebSocketException, OSError, TimeoutError, KeyError, ValueError) as exc:
            await self.queue.put(("failed", f"{type(exc).__name__} {str(exc)[:120]}"))

    async def listen(self) -> None:
        """Words as they come. At the end of an utterance, the whole of what was said goes to the model."""
        heard = {}
        async for raw in self.ears:
            m = json.loads(raw)
            kind = m.get("event")
            if kind == "transcript.partial" and m.get("text", "").strip():
                await self.queue.put(("words", (self.turn, m["text"].strip(), False)))
                heard[self.turn] = m["text"].strip()
            elif kind == "transcript.final":
                text = m.get("text", "").strip()
                if text:
                    await self.queue.put(("words", (self.turn, text, True)))
                self.turn += 1
                self.hearing = self.open  # false unless the next utterance has begun already
                if not text and not (self.dropped and commands.after_call(self.pending)):
                    continue
                self.dropped = False
                if self.offered or self.answered:  # the doctor went on: what was prepared is for half a sentence
                    self.offered, self.answered = None, ""
                    await self.queue.put(("interrupted", None))
                self.pending = f"{self.pending} {text}".strip()
                if self.hearing:
                    self.dropped = True  # more is coming: decide then
                elif commands.after_call(self.pending):
                    self._start(self._decide(first=True))
            elif kind == "error" and m.get("is_fatal"):
                raise Failed(f"ears {m.get('code')}")
        raise Failed("ears closed")

    async def _decide(self, first: bool, spare: str = "") -> None:
        allowed = self.allowed() if self.allowed else None
        said = [{"role": "user", "content": self.pending}] if first and self.pending else []
        try:
            r = await self._first({
                "model": get_settings().sarvam_brain, "messages": [*self.messages, *said], "tools": functions([t for t in self.tools if allowed is None or t["name"] in allowed]),
                "tool_choice": "auto", "parallel_tool_calls": False, "temperature": 0.1, "max_tokens": 400})
            if r.status_code != 200:
                raise Failed(f"brain HTTP {r.status_code}")
            message = r.json()["choices"][0]["message"]
        except (httpx.HTTPError, Failed):
            if first or not spare:
                raise
            message = {"content": spare}  # the action is done already: say so in the app's own words
        if calls := message.get("tool_calls"):
            self.offered = calls[0]
            try:
                args = json.loads(calls[0]["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            await self.queue.put(("call", (calls[0].get("id") or "call", calls[0]["function"]["name"], args if isinstance(args, dict) else {})))
            return
        await self._speak(re.sub(r"[*_#`]+", "", message.get("content") or "").strip())

    async def _first(self, body: dict):
        """The quicker of two identical requests, the second sent only if the first is slow."""
        def ask():
            return asyncio.create_task(self.http.post("/v2/chat/completions", headers={"x-session-affinity": self.session}, timeout=DECIDE_S, json=body))
        jobs = {ask()}
        try:
            done, _ = await asyncio.wait(jobs, timeout=AGAIN_S)
            if not done:
                jobs.add(ask())
            while True:
                done, left = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
                good = next((j for j in done if j.exception() is None and j.result().status_code == 200), None)
                if good is not None or not left:
                    return (good or done.pop()).result()
                jobs = left
        finally:
            for j in jobs:
                j.cancel()

    async def _speak(self, text: str, keep: bool = False) -> None:
        if not text:
            await self.queue.put(("turn", None))
            return
        self.answered = text
        await self.queue.put(("said", text))
        try:
            async for pcm in speech(text):
                await self.queue.put(("audio", pcm))
        except (Failed, websockets.WebSocketException, OSError, TimeoutError, ValueError) as exc:
            log.warning("no voice from Sarvam: %s", type(exc).__name__)
            await self.queue.put(("read", text))  # the computer's own voice says it
        await self.queue.put(("turn", None))

    async def events(self) -> AsyncIterator[tuple]:
        while True:
            kind, value = await self.queue.get()
            if kind == "failed":
                raise Failed(value)
            yield kind, value


async def speech(text: str, voice: str = "") -> AsyncIterator[bytes]:
    """The words as sound, 24 kHz, as they are made."""
    s, code = get_settings(), language(text)
    async with asyncio.timeout(SPEAK_S + len(text) / 8):
        async with websockets.connect(f"wss://{HOST}/text-to-speech/ws?" + urlencode({"model": "bulbul:v4-flash", "send_completion_event": "true"}),
                                      additional_headers={"api-subscription-key": s.sarvam_api_key}, max_size=None, open_timeout=SPEAK_S) as ws:
            await ws.send(json.dumps({"type": "config", "data": {"language_code": code, "speaker": voice or VOICES.get(code, VOICES["en-IN"]), "speech_sample_rate": 24000, "output_audio_codec": "linear16", "pace": 1.0}}))
            await ws.send(json.dumps({"type": "text", "data": {"text": text[:2400]}}))
            await ws.send(json.dumps({"type": "flush"}))
            odd = b""
            async for raw in ws:
                m = json.loads(raw)
                if m.get("type") == "audio":
                    pcm = base64.b64decode(m["data"]["audio"])
                    if pcm[:4] == b"RIFF":
                        pcm = pcm[pcm.find(b"data") + 8 :]
                    pcm = odd + pcm
                    odd = pcm[len(pcm) // 2 * 2 :]
                    if len(pcm) > 1:
                        yield pcm[: len(pcm) // 2 * 2]
                elif m.get("type") == "event" and m["data"].get("event_type") == "final":
                    return
                elif m.get("type") == "error":
                    raise Failed(f"mouth {m['data'].get('code')}")


@asynccontextmanager
async def connect(system: str, tools: list[dict], hints: list[str]):
    s = get_settings()
    head = {"api-subscription-key": s.sarvam_api_key}
    q = {"language_code": "auto", "model": "saaras:v4", "stream_type": "fast", "mode": "codemix", "endpointing": "manual", "sample_rate": "16000", "encoding": "linear16",
         "keyterms": json.dumps([h[:64] for h in hints][:50], ensure_ascii=False)}
    try:
        ears = await websockets.connect(f"wss://{HOST}/speech-to-text-realtime/ws?{urlencode(q)}", additional_headers=head, max_size=None, open_timeout=5)
    except (OSError, TimeoutError, websockets.WebSocketException) as exc:
        raise Failed(f"ears {type(exc).__name__} {str(exc)[:80]}") from None
    async with httpx.AsyncClient(base_url=f"https://{HOST}", headers=head) as http:
        link = Link(ears, http, system, tools)
        listening = asyncio.create_task(link._guard(link.listen()))
        try:
            yield link
        finally:
            for job in (listening, link.job):
                if job is not None:
                    job.cancel()
            await ears.close()

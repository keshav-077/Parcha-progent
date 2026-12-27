"""One spoken conversation: sound in, sound and requested actions out. Sarvam first, Gemini Live as the backup. It decides nothing itself."""
import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import websockets

from app.config import get_settings
from app.providers import sarvam
from app.providers.live import URL

log = logging.getLogger("parcha.agent")
Event = tuple[str, object]  # audio bytes | said text | heard text | call (id, name, args) | turn None | interrupted None | cancelled None
#                              and from Sarvam: words (turn, text, done) | read text
REST_S = 60.0  # a provider that failed is left alone for this long
_resting: dict[str, float] = {}


class AgentUnavailable(Exception):
    pass


BROKEN = (AgentUnavailable, sarvam.Failed)


class Link:
    reads_words = False
    allowed = None

    def __init__(self, ws):
        self.ws = ws

    def accept(self) -> None:
        pass

    def drop(self) -> None:
        pass

    def current(self, call_id: str = "") -> bool:
        return True

    async def _send(self, body: dict) -> None:
        try:
            await self.ws.send(json.dumps(body))
        except websockets.ConnectionClosed as exc:
            raise AgentUnavailable(str(exc)[:120]) from None

    async def begin(self) -> None:
        """This model hears by itself when somebody starts to speak."""

    async def hear(self, pcm: bytes) -> None:
        await self._send({"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}})

    async def flush(self) -> None:
        """The doctor has stopped speaking: answer now. In a noisy room the model would keep waiting."""
        await self._send({"realtimeInput": {"audioStreamEnd": True}})

    async def tell(self, text: str) -> None:
        """A message from the app, not from the doctor."""
        await self._send({"realtimeInput": {"text": text}})

    async def context(self, text: str) -> None:
        """Something to know, without answering now."""
        await self._send({"clientContent": {"turns": [{"role": "user", "parts": [{"text": text}]}], "turnComplete": False}})

    async def result(self, call_id: str, name: str, body: dict) -> None:
        await self._send({"toolResponse": {"functionResponses": [{"id": call_id, "name": name, "response": body}]}})

    async def events(self) -> AsyncIterator[Event]:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                for c in (m.get("toolCall") or {}).get("functionCalls", []):
                    yield "call", (c.get("id", ""), c.get("name", ""), c.get("args") or {})
                if m.get("toolCallCancellation"):
                    yield "cancelled", None
                content = m.get("serverContent") or {}
                if text := (content.get("inputTranscription") or {}).get("text"):
                    yield "heard", text
                if text := (content.get("outputTranscription") or {}).get("text"):
                    yield "said", text
                for part in (content.get("modelTurn") or {}).get("parts", []):
                    if data := (part.get("inlineData") or {}).get("data"):
                        yield "audio", base64.b64decode(data)
                if content.get("interrupted"):
                    yield "interrupted", None
                if content.get("turnComplete"):
                    yield "turn", None
        except websockets.ConnectionClosed as exc:
            raise AgentUnavailable(str(exc)[:120]) from None


def order() -> list[str]:
    """Who may be asked now, the first choice first."""
    s = get_settings()
    have = [name for name, key in (("sarvam", s.sarvam_api_key), ("gemini", s.gemini_api_key)) if key]
    return [n for n in have if _resting.get(n, 0) < time.monotonic()] or have[-1:] or ["gemini"]


def rest(name: str) -> None:
    _resting[name] = time.monotonic() + REST_S


@asynccontextmanager
async def connect(system: str, tools: list[dict], provider: str = "gemini", hints: list[str] | None = None):
    if provider == "sarvam":
        try:
            async with sarvam.connect(system, tools, hints or []) as link:
                yield link
        except sarvam.Failed as exc:
            raise AgentUnavailable(str(exc)) from None
        return
    s, last = get_settings(), "not configured"
    if s.gemini_api_key:
        for model in s.assistant_models.split(","):
            ws = None
            try:
                ws = await websockets.connect(URL, additional_headers={"x-goog-api-key": s.gemini_api_key}, max_size=None, open_timeout=6)
                await ws.send(json.dumps({"setup": {
                    "model": f"models/{model.strip()}", "generationConfig": {"responseModalities": ["AUDIO"]},
                    "inputAudioTranscription": {}, "outputAudioTranscription": {},
                    "systemInstruction": {"parts": [{"text": system}]}, "tools": [{"functionDeclarations": tools}]}}))
                if "setupComplete" not in json.loads(await asyncio.wait_for(ws.recv(), 6)):
                    raise AgentUnavailable("setup refused")
            except (OSError, TimeoutError, websockets.WebSocketException, AgentUnavailable, ValueError) as exc:
                last = f"{type(exc).__name__} {str(exc)[:120]}"
                log.warning("voice model unavailable model=%s %s", model, last)
                if ws is not None:
                    await ws.close()
                continue
            try:
                yield Link(ws)
            finally:
                await ws.close()
            return
    raise AgentUnavailable(last)

"""One spoken conversation with a live voice model: sound in, sound and requested actions out. It decides nothing itself."""
import asyncio
import base64
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import websockets

from app.config import get_settings
from app.providers.live import URL

log = logging.getLogger("parcha.agent")
Event = tuple[str, object]  # audio bytes | said text | heard text | call (id, name, args) | turn None | interrupted None


class AgentUnavailable(Exception):
    pass


class Link:
    def __init__(self, ws):
        self.ws = ws

    async def _send(self, body: dict) -> None:
        try:
            await self.ws.send(json.dumps(body))
        except websockets.ConnectionClosed as exc:
            raise AgentUnavailable(str(exc)[:120]) from None

    async def hear(self, pcm: bytes) -> None:
        await self._send({"realtimeInput": {"audio": {"data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}})

    async def flush(self) -> None:
        """The doctor has stopped speaking: answer now. In a noisy room the model would keep waiting."""
        await self._send({"realtimeInput": {"audioStreamEnd": True}})

    async def tell(self, text: str) -> None:
        """A message from the app, not from the doctor."""
        await self._send({"realtimeInput": {"text": text}})

    async def result(self, call_id: str, name: str, body: dict) -> None:
        await self._send({"toolResponse": {"functionResponses": [{"id": call_id, "name": name, "response": body}]}})

    async def events(self) -> AsyncIterator[Event]:
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                for c in (m.get("toolCall") or {}).get("functionCalls", []):
                    yield "call", (c.get("id", ""), c.get("name", ""), c.get("args") or {})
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


@asynccontextmanager
async def connect(system: str, tools: list[dict]):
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

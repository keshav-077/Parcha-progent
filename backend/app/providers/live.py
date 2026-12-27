"""Live text while people talk. A comfort for the doctor: never stored, never used to write the prescription."""
import asyncio
import base64
import json
import logging
import time
from collections.abc import Awaitable, Callable

import websockets

from app.config import get_settings
from app.rx.formulary import vocabulary

log = logging.getLogger("parcha.live")
URL = ("wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
       "GenerativeService.BidiGenerateContent")
ROTATE_S = 9 * 60  # a session is limited to 10 minutes
Emit = Callable[[int, str, bool], Awaitable[None]]  # turn number, text so far, finished?


class LiveText:
    """One upstream session at a time; a fresh one per recorded stretch and before the time limit."""

    def __init__(self, emit: Emit, failed: Callable[[], Awaitable[None]], hints: list[str] | None = None):
        self.emit, self.failed, self.hints = emit, failed, hints
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=600)
        self.turn = 0
        self.task: asyncio.Task | None = None
        self.late = False  # words still arriving belong to the stretch before the pause

    def feed(self, pcm: bytes) -> None:
        if self.task is None:
            self.task = asyncio.create_task(self._run())
        if not self.queue.full():
            self.queue.put_nowait(pcm)

    def new_stretch(self) -> None:
        if self.task is not None and not self.queue.full():
            self.late = True  # an old "go private" must not stop the new stretch
            self.queue.put_nowait(None)

    def settle(self) -> None:
        """The speaker has finished: ask for the final words now instead of after a pause."""
        if self.task is not None and not self.queue.full():
            self.queue.put_nowait(b"")

    def close(self) -> None:
        if self.task is not None:
            self.task.cancel()

    async def _run(self) -> None:
        failures = 0
        while failures < 4:
            try:
                await self._session()
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - recording goes on without live text
                failures += 1
                closed = getattr(exc, "rcvd", None)
                log.warning("live text interrupted: %s %s", type(exc).__name__, f"{closed.code} {closed.reason[:120]}" if closed else "")
                if failures == 1:
                    await self.failed()
                await asyncio.sleep(min(8, 2**failures))
        while True:  # keep draining so the recorder is never held up
            await self.queue.get()

    async def _session(self) -> None:
        s = get_settings()
        if not s.gemini_api_key:
            raise RuntimeError("not configured")
        async with websockets.connect(URL, additional_headers={"x-goog-api-key": s.gemini_api_key}, max_size=None, open_timeout=10) as ws:
            await ws.send(json.dumps({"setup": {
                "model": f"models/{s.live_model}", "generationConfig": {"responseModalities": ["TEXT"]},
                "inputAudioTranscription": {"languageCodes": [], "customVocabulary": self.hints or vocabulary()}}}))
            if "setupComplete" not in json.loads(await asyncio.wait_for(ws.recv(), 10)):
                raise RuntimeError("setup refused")
            self.turn += 1
            self.late = False
            reader = asyncio.create_task(self._read(ws))
            try:
                await self._write(ws, reader)
                await asyncio.wait({reader}, timeout=3)
            finally:
                reader.cancel()

    async def _write(self, ws, reader: asyncio.Task) -> None:
        until, quiet = time.monotonic() + ROTATE_S, False
        while time.monotonic() < until:
            if reader.done():
                reader.result()
                return
            try:
                pcm = await asyncio.wait_for(self.queue.get(), 1.5)
            except TimeoutError:
                if not quiet:  # nothing arriving: settle what was said
                    await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
                    quiet = True
                continue
            if pcm is None:
                break
            if not pcm:
                await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
                quiet = True
                continue
            quiet = False
            await ws.send(json.dumps({"realtimeInput": {"audio": {
                "data": base64.b64encode(pcm).decode(), "mimeType": "audio/pcm;rate=16000"}}}))
        await ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))

    async def _read(self, ws) -> None:
        async for raw in ws:
            content = json.loads(raw).get("serverContent") or {}
            if self.late:
                continue
            if text := (content.get("interimInputTranscription") or {}).get("text"):
                await self.emit(self.turn, text, False)
            if text := (content.get("inputTranscription") or {}).get("text"):
                await self.emit(self.turn, text, True)
                self.turn += 1

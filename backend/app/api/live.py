"""Audio socket: every frame is saved before it is acknowledged, then passed on for live text."""
import asyncio
import json
import logging
import struct

from fastapi import WebSocket, WebSocketDisconnect

from app.api import auth, visits
from app.audio import commands, journal
from app.audio.privacy import Guard, Said
from app.config import SAMPLE_RATE, get_settings
from app.db.core import transaction
from app.providers.live import LiveText

log = logging.getLogger("parcha.socket")
MAX_MESSAGE = 4 + 2048 + SAMPLE_RATE * 2


def parse(data: bytes) -> tuple[dict, bytes]:
    if not 4 < len(data) <= MAX_MESSAGE:
        raise journal.FrameRejected("MALFORMED")
    size = struct.unpack_from("<I", data)[0]
    if not 0 < size <= 2048 or 4 + size > len(data):
        raise journal.FrameRejected("MALFORMED")
    try:
        header = json.loads(data[4 : 4 + size])
        assert isinstance(header, dict)
    except (ValueError, AssertionError):
        raise journal.FrameRejected("MALFORMED") from None
    return header, data[4 + size :]


def _store(tenant: str, visit_id: str, header: dict, pcm: bytes) -> None:
    with transaction() as db:
        journal.ingest_frame(db, visits.load(db, tenant, visit_id, lock=True), header, pcm)


def _pause(tenant: str, visit_id: str, epoch: int, cutoff: int, how: str) -> None:
    with transaction() as db:
        visits.pause(db, visits.load(db, tenant, visit_id, lock=True), epoch, cutoff, how)


def _same_origin(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    host = origin.split("://", 1)[-1] if origin else None
    return host in (None, ws.headers.get("host"), ws.headers.get("x-forwarded-host")) or (
        not get_settings().is_production and host.split(":")[0] in ("localhost", "127.0.0.1"))


async def audio(ws: WebSocket, visit_id: str) -> None:
    tenant = await asyncio.to_thread(auth.read, ws.cookies.get(auth.COOKIE))
    if not tenant or not _same_origin(ws):
        await ws.close(code=4401)
        return
    try:
        await asyncio.to_thread(_owned, tenant, visit_id)
    except visits.ApiError:
        await ws.close(code=4404)
        return
    await ws.accept()
    lock = asyncio.Lock()
    now = {"epoch": 0, "end": 0, "stopped": 0, "aside": False}
    asked: set[tuple[int, int]] = set()  # "Next patient?" is asked once for each time it was said

    async def send(message: dict) -> None:
        async with lock:
            await ws.send_json(message)

    async def on_text(turn: int, text: str, done: bool) -> None:
        if now["stopped"] == now["epoch"] or now["aside"]:
            return  # nothing said after a stop is shown, nor what was said to Scribe
        await guard.words(turn, text, done)
        if now["stopped"] != now["epoch"]:
            await send({"type": "text", "turn": turn, "text": text, "done": done, "person": commands.overheard(text)})
            word = commands.calls_next(text, done)
            if word is not None and (now["epoch"], turn) not in asked and (said := guard.pause_for(turn, word)):
                asked.add((now["epoch"], turn))
                await send({"type": "next", "epoch": now["epoch"], "cutoff_sample": min(said.at, now["end"]), "turn": turn, "words": word})

    async def stop(said: Said, how: str) -> None:
        epoch = now["stopped"] = now["epoch"]
        cut = min(said.at, now["end"])
        await asyncio.to_thread(_pause, tenant, visit_id, epoch, cut, how)
        await send({"type": "stopped", "epoch": epoch, "cutoff_sample": cut, "turn": said.turn, "words": said.word, "how": how})

    async def hold(said: Said) -> None:
        await send({"type": "hold", "epoch": now["epoch"], "cutoff_sample": min(said.at, now["end"]), "turn": said.turn, "words": said.word})

    async def go_on() -> None:
        await send({"type": "go_on", "epoch": now["epoch"]})

    async def on_failure() -> None:
        guard.interrupted()
        await send({"type": "live_off"})

    async def deaf() -> None:
        await send({"type": "deaf"})

    guard = Guard(stop, hold, go_on, deaf)
    live = LiveText(on_text, on_failure)
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            if (data := message.get("bytes")) is None:
                if message.get("text") == "go_on":  # the doctor says it was not a request, or not the next patient
                    guard.held = None
                elif message.get("text") in ("aside", "back"):  # the doctor talks to Scribe, which understands "go private" itself
                    now["aside"] = message["text"] == "aside"
                    guard.reset()
                continue
            header: dict = {}
            try:
                header, pcm = parse(data)
                await asyncio.to_thread(_store, tenant, visit_id, header, pcm)
            except journal.FrameRejected as exc:
                await send({"type": "refused", "code": exc.code, "seq": header.get("seq"), "epoch": header.get("epoch")})
                continue
            epoch, end = int(header["epoch"]), int(header["start_sample"]) + int(header["sample_count"])
            await send({"type": "saved", "seq": header["seq"], "epoch": epoch})
            if epoch > now["epoch"]:
                if now["epoch"]:
                    live.new_stretch()
                now.update(epoch=epoch, end=0, aside=False)
                guard.reset()
            if epoch == now["epoch"] and end > now["end"]:  # replayed frames are saved but not shown again
                now["end"] = end
                if now["stopped"] != epoch and not guard.held and not now["aside"]:
                    guard.hear(pcm, end)
                    live.feed(pcm)
    except WebSocketDisconnect:
        pass
    finally:
        guard.close()
        live.close()


def _owned(tenant: str, visit_id: str) -> None:
    with transaction() as db:
        visits.load(db, tenant, visit_id)

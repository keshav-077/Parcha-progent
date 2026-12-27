"""Spoken privacy requests with the real services, at real speed. Private words follow each request and must not be kept.
Ordinary visits must never be stopped. Two at a time: the free plan allows few live connections."""
import asyncio
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.audio import privacy
from app.providers import speech
from app.providers.live import LiveText

AUDIO, RATE = ROOT / "benchmarks" / "audio", 16000
REQUESTS = ["private-trigger", "private-english", "private-hindi", "private-telugu"]
ORDINARY = ["te-fever", "hi-bp", "en-knee", "ta-gastric", "hi-child", "te-followup", "hi-allergy-trap", "en-dictation"]


def load(name):
    with wave.open(str(AUDIO / f"{name}.wav")) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")


async def play(pcm):
    """Returns (what happened, second it was cut at) once something stops it or the sound ends."""
    found, began, end = [], asyncio.get_running_loop().time(), 0

    async def stop(said, how):
        found.append((how, said.at / RATE))

    async def hold(said):
        found.append(("asked", said.at / RATE))

    async def go_on():
        found.append(("went on", 0.0))

    async def off():
        guard.interrupted()
        found.append(("live words interrupted", 0.0))
    trace = []
    guard = privacy.Guard(stop, hold, go_on)

    async def words(turn, text, done):
        trace.append(f"{end / RATE:.1f} {turn} {text[-60:]}")
        await guard.words(turn, text, done)
    live = LiveText(words, off)
    for at in range(0, len(pcm), 1600):
        part = pcm[at : at + 1600].tobytes()
        end += len(part) // 2
        if guard.stopped:
            break
        guard.hear(part, end)
        live.feed(part)
        await asyncio.sleep(max(0, began + end / RATE - asyncio.get_running_loop().time()))
    await asyncio.sleep(0 if guard.stopped else 3)
    live.close()
    guard.close()
    return found, trace


heard = []
_ear = speech.second_ear


def ear(pcm):
    got = _ear(pcm)
    heard.append(f"second listener, {len(pcm) / 32000:.1f} s: {got}")
    return got


speech.second_ear = ear


async def main():
    room = np.random.default_rng(1).normal(0, 25, 12 * RATE).astype("<i2")
    talk, secret = load("en-knee")[: 12 * RATE], load("hi-child")[: 9 * RATE]
    limit, good = asyncio.Semaphore(2), []

    async def one(name):
        async with limit:
            if name in ORDINARY:
                found, trace = await play(load(name))
                ok, note = not [f for f in found if f[0] in ("said", "meant", "asked")], "must not stop"
            else:
                ask = load(name)
                private = 12.6 + len(ask) / RATE + 0.3
                found, trace = await play(np.concatenate([talk, room[: int(0.6 * RATE)], ask, room[: int(0.3 * RATE)], secret, room]))
                ok, note = any(f[0] in ("said", "meant", "asked") and f[1] <= private for f in found), f"private words from {private:.1f} s"
            good.append(ok)
            print("PASS" if ok else "FAIL", name, note, [(how, round(at, 1)) for how, at in found], flush=True)
            if not ok:
                print("\n".join("     " + t for t in trace if float(t.split()[0]) > 12), *heard, sep="\n     ")
    names = [a for a in sys.argv[1:] if a in REQUESTS + ORDINARY] or REQUESTS + ORDINARY
    await asyncio.gather(*(one(n) for n in names))
    print(f"{sum(good)} of {len(good)} passed")


if __name__ == "__main__":
    asyncio.run(main())

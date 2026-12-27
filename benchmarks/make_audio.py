"""Make two-voice role-play recordings from invented scripts (Gemini text-to-speech). Audio is git-ignored."""
import base64
import io
import json
import re
import sys
import wave
from pathlib import Path

import av
import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = json.loads((ROOT / "benchmarks" / "consultations.json").read_text(encoding="utf-8"))
MODELS = ["gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]


def key() -> str:
    env = dict(x.split("=", 1) for x in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if "=" in x and x[0] != "#")
    return env["GEMINI_API_KEY"]


def speak(text: str) -> bytes | None:
    voices = [{"speaker": s, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": v}}} for s, v in (("Doctor", "Charon"), ("Patient", "Kore"))]
    body = {
        "contents": [{"parts": [{"text": "TTS this busy Indian clinic conversation at a natural, quick pace:\n" + text}]}],
        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"multiSpeakerVoiceConfig": {"speakerVoiceConfigs": voices}}},
    }
    for model in MODELS:
        r = httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                       headers={"x-goog-api-key": key()}, json=body, timeout=180)
        if r.status_code == 200:
            part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
            rate = int(re.search(r"rate=(\d+)", part["mimeType"]).group(1)) if "rate=" in part["mimeType"] else 24000
            print("  ", model, part["mimeType"])
            return to_16k(base64.b64decode(part["data"]), rate, part["mimeType"])
        print("  ", model, r.status_code, r.json().get("error", {}).get("message", "")[:140].replace("\n", " "))
    return None


def to_16k(raw: bytes, rate: int, mime: str) -> bytes:
    if raw[:4] != b"RIFF" and ("l16" in mime.lower() or "pcm" in mime.lower()):
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
            w.writeframes(raw)
        raw = buf.getvalue()
    out = []
    with av.open(io.BytesIO(raw)) as c:
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for f in c.decode(audio=0):
            out += [x.to_ndarray().reshape(-1) for x in rs.resample(f)]
        out += [x.to_ndarray().reshape(-1) for x in rs.resample(None)]
    return np.concatenate(out).astype("<i2").tobytes()


if __name__ == "__main__":
    only = sys.argv[1:]
    for item in SCRIPTS:
        path = ROOT / "benchmarks" / "audio" / f"{item['name']}.wav"
        if (only and item["name"] not in only) or path.exists():
            continue
        print(item["name"])
        if pcm := speak(item["text"]):
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
                w.writeframes(pcm)
            print("   saved", round(len(pcm) / 32000, 1), "s")

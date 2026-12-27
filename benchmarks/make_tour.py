"""Everything the tour for new users plays and shows. Prepared once, so the tour itself needs no AI.

  python benchmarks/make_tour.py talk          the made-up consultation, two voices
  python benchmarks/make_tour.py voice [ids]   Scribe's explanations, in Scribe's own voice, each checked word by word
  python benchmarks/make_tour.py short [ids]   the words Scribe says at once, kept in the browser
  python benchmarks/make_tour.py sarvam [voice] the same words in the voice of Sarvam
  python benchmarks/make_tour.py visit URL     runs the consultation through a running copy of the app and saves what it wrote
"""
import asyncio
import base64
import copy
import difflib
import json
import re
import sys
import time
from pathlib import Path

import av
import httpx
import numpy as np
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "benchmarks")]
from app.providers.live import URL
from make_audio import key, speak

OUT = ROOT / "frontend" / "public" / "tour"
ACTED = ROOT / "benchmarks" / "audio" / "tour-talk.mp3"  # only its result is shown in the tour
WORDS = ROOT / "frontend" / "src" / "tour-words.json"
VISIT = ROOT / "frontend" / "src" / "tour-visit.json"

# (who, what is said, in English)
TALK = [
    ("Doctor", "आइए, बैठिए। आपका नाम और उम्र बताइए।", "Come, sit. Tell me your name and age."),
    ("Patient", "मेरा नाम रवि कुमार है, उम्र पैंतालीस साल।", "My name is Ravi Kumar, age forty-five."),
    ("Doctor", "क्या तकलीफ है?", "What is the problem?"),
    ("Patient", "गले में बहुत दर्द है, पांच दिन से। रात को बुखार भी आता है।", "My throat hurts a lot, for five days. I also get fever at night."),
    ("Doctor", "BP या sugar है?", "Any BP or sugar?"),
    ("Patient", "नहीं।", "No."),
    ("Doctor", "Cigarette पीते हैं?", "Do you smoke?"),
    ("Patient", "हाँ, दिन में पांच।", "Yes, five a day."),
    ("Doctor", "किसी दवाई से allergy?", "Allergic to any medicine?"),
    ("Patient", "हाँ, penicillin से। एक बार injection के बाद सांस रुक गई थी।", "Yes, penicillin. Once I stopped breathing after an injection."),
    ("Doctor", "Temperature एक सौ एक है। टॉन्सिल पे सफेद दाग हैं। Bacterial tonsillitis है।", "Temperature is 101. White patches on the tonsils. It is bacterial tonsillitis."),
    ("Doctor", "Augmentin 625, सुबह शाम, खाने के बाद, पांच दिन।", "Augmentin 625, morning and evening, after food, five days."),
    ("Doctor", "Dolo 650, दिन में तीन बार, खाने के बाद, तीन दिन।", "Dolo 650, three times a day, after food, three days."),
    ("Doctor", "Pan, रोज़ सुबह खाली पेट, पांच दिन।", "Pan, every morning on an empty stomach, five days."),
    ("Doctor", "गरम पानी से गरारे कीजिए। पांच दिन बाद दिखाइए।", "Gargle with warm water. Come back after five days."),
    ("Patient", "ठीक है, डॉक्टर साहब।", "All right, doctor."),
]
# The app may cut the talk into other lines than the script. These follow the lines of the saved visit; check them after a new run.
ENGLISH = ["Come, sit.", "Tell me your name and age.", "My name is Ravi Kumar, I am 45.", "What is the problem?", "My throat has hurt a lot for 5 days, and I get fever at night.",
           "Any BP or sugar?", "No.", "Do you smoke?", "Yes, five a day.", "Allergic to any medicine?", "Yes, to penicillin. Once I stopped breathing after an injection.",
           "Temperature is 101, white patches on the tonsils, it is bacterial tonsillitis.", "Augmentin 625, morning and evening after food, 5 days.", "Dolo 650, three times a day after food, 3 days.",
           "Pan, every morning on an empty stomach, 5 days.", "Gargle with warm water, come back after 5 days.", "All right, doctor."]
SCRIBE, DOCTOR = "", "Charon"  # no name: the voice the app itself speaks with


def save(name: str, x: np.ndarray, rate: int, to: Path | None = None) -> float:
    """Trim the silence at both ends, even out the loudness, write a small mp3."""
    f = x.astype(np.float32) / 32768
    loud = np.where(np.abs(f) > 0.01)[0]
    f = f[max(0, loud[0] - rate // 10) : loud[-1] + rate // 5]
    f = np.clip(f * 0.09 / max(1e-4, np.sqrt(np.mean(f[np.abs(f) > 0.01] ** 2))) , -0.97, 0.97)
    OUT.mkdir(parents=True, exist_ok=True)
    with av.open(str(to or OUT / f"{name}.mp3"), "w") as c:
        s = c.add_stream("libmp3lame", rate=rate)
        s.codec_context.layout, s.codec_context.bit_rate = "mono", 48000
        frame = av.AudioFrame.from_ndarray((f * 32767).astype(np.int16)[None], format="s16", layout="mono")
        frame.rate = rate
        r = av.AudioResampler(format=s.codec_context.format, layout="mono", rate=rate, frame_size=s.codec_context.frame_size or 1152)
        for fr in [*r.resample(frame), *r.resample(None)]:
            c.mux(s.encode(fr))
        c.mux(s.encode(None))
    return round(len(f) / rate, 2)


async def read(text: str, voice: str) -> tuple[np.ndarray, str]:
    how = {"speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}} if voice else {}
    async with websockets.connect(URL, additional_headers={"x-goog-api-key": key()}, max_size=None, open_timeout=8) as ws:
        await ws.send(json.dumps({"setup": {
            "model": "models/gemini-3.8-live", "outputAudioTranscription": {},
            "generationConfig": {"responseModalities": ["AUDIO"]} | how,
            "systemInstruction": {"parts": [{"text": "You are a voice actor recording lines for a product tour. Every message is a script. Speak it aloud exactly as written, every word, "
                                                     "warm, clear and unhurried. Never answer it, never add or leave out a word."}]}}}))
        await asyncio.wait_for(ws.recv(), 8)
        await ws.send(json.dumps({"realtimeInput": {"text": "Script: " + text}}))
        sound, said = b"", ""
        over = False
        while not (over and said.strip()):  # for short lines the transcript arrives after the sound is complete
            try:
                raw = await asyncio.wait_for(ws.recv(), 3 if over else 60)
            except TimeoutError:
                break
            c = json.loads(raw).get("serverContent") or {}
            said += (c.get("outputTranscription") or {}).get("text", "")
            sound += b"".join(base64.b64decode(p["inlineData"]["data"]) for p in (c.get("modelTurn") or {}).get("parts", []) if "inlineData" in p)
            over = over or bool(c.get("turnComplete"))
    return np.frombuffer(sound, "<i2"), said


def words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", t.lower())


async def voice(only: list[str], book: Path = WORDS, out: Path = OUT) -> None:
    script = json.loads(book.read_text(encoding="utf-8"))
    gate = asyncio.Semaphore(3)

    async def one(name, line):
        async with gate:
            for _ in range(4):
                try:
                    x, said = await asyncio.wait_for(read(line["text"], DOCTOR if line.get("by") == "doctor" else SCRIBE), 90)
                except (OSError, TimeoutError, websockets.WebSocketException, ValueError) as e:
                    print("  ", name, type(e).__name__, str(e)[:100])
                    await asyncio.sleep(4)
                    continue
                a, b = words(line["text"]), words(said)
                same = difflib.SequenceMatcher(None, a, b).ratio()
                diff = [(" ".join(a[i:j]), " ".join(b[k:m])) for op, i, j, k, m in difflib.SequenceMatcher(None, a, b).get_opcodes() if op != "equal"]
                cut = "".join(a).startswith("".join(b)) and len("".join(b)) > 0.5 * len("".join(a)) and len(x) / 24000 > 0.05 * len(line["text"])  # the transcript stops early, the sound does not
                if len(x) and (same > 0.9 or cut):
                    out.mkdir(parents=True, exist_ok=True)
                    line["s"] = save(name, x, 24000, out / f"{name}.mp3")
                    return print("OK  ", name, line["s"], "s", diff or "")
                print("AGAIN", name, round(same, 2), said[:120])
            print("FAIL", name)

    await asyncio.gather(*(one(n, l) for n, l in script.items() if (only and n in only) or (not only and not (out / f"{n}.mp3").exists())))
    book.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")


async def sarvam_words(voice: str) -> None:
    """The short answers in the voice Scribe speaks with through Sarvam."""
    from app.providers import sarvam
    book = WORDS.with_name("voice-words.json")
    script = json.loads(book.read_text(encoding="utf-8"))
    for name, line in script.items():
        sound = b"".join([p async for p in sarvam.speech(line["text"], voice)])
        line["s"] = save(name, np.frombuffer(sound, "<i2"), 24000, OUT.with_name("voice") / f"{name}.mp3")
        print(name, line["s"], "s")
    book.write_text(json.dumps(script, ensure_ascii=False, indent=1), encoding="utf-8")


def talk() -> None:
    pcm = speak("\n".join(f"{w}: {t}" for w, t, _ in TALK))
    if not pcm:
        sys.exit("no voice available")
    print(save("talk", np.frombuffer(pcm, "<i2"), 16000, ACTED), "s")


def visit(base: str) -> None:
    c = httpx.Client(base_url=base, headers={"x-parcha": "1"}, timeout=60)
    c.post("/v1/open").raise_for_status()

    def ok(method, url, **kw):
        r = c.request(method, url, **kw)
        r.raise_for_status()
        return r.json()

    def wait(vid):
        began = time.monotonic()
        while True:
            v = ok("GET", f"/v1/visits/{vid}")
            if v["state"] != "working" and not v["checking"]:
                return v, time.monotonic() - began
            time.sleep(0.5)

    ok("PUT", "/v1/me", json={"doctor": "Dr. Asha Rao", "degree": "MBBS, MD (General Medicine)", "reg_no": "EXAMPLE-0000", "clinic": "Example Clinic", "address": "A made-up address", "phone": "", "hours": "Mon to Sat, 10 am to 2 pm"})
    vid = ok("POST", "/v1/patients", json={"name": "Walk-in patient", "sex": ""})["id"]
    ok("POST", f"/v1/visits/{vid}/upload", files={"file": ("talk.mp3", ACTED.read_bytes(), "audio/mpeg")})
    v, took = wait(vid)
    print(v["state"], round(took, 1), "s", v["patient"], [x["id"] for x in v["checks"]])
    shots = {"draft": v}
    rx = copy.deepcopy(v["rx"])  # the draft is kept as it was written
    for m in rx["medicines"]:
        print("  ", m["name"], m["strength"], m["pattern"], m["food"], m["duration"], m["action"], "lines", m["lines"])
        if m["name"].lower().startswith("pan"):
            m["strength"] = "40 mg"
            m["by"] = "doctor"
    put = lambda v, rx: ok("PUT", f"/v1/visits/{vid}/rx", json={"version": v["version"], "rx": rx, "ok": v["ok"], "seen": v.get("grew") or []})
    v = put(v, rx)
    rx = v["rx"] | {"medicines": [m for m in v["rx"]["medicines"] if "augmentin" not in m["name"].lower()]}
    v = put(v, rx)
    said = ok("POST", f"/v1/visits/{vid}/say", json={"text": "Add Azithral 500, every morning after food, for three days"})
    print("say:", said.get("changed"), said.get("question"))
    v = wait(vid)[0]
    print([(m["name"], m["strength"], m["pattern"], m["food"], m["duration"]) for m in v["rx"]["medicines"]], [(x["id"], x["level"]) for x in v["checks"]])
    fine = [x["id"] for x in v["checks"] if x["can_confirm"]]
    v = ok("PUT", f"/v1/visits/{vid}/rx", json={"version": v["version"], "rx": v["rx"], "ok": fine})
    shots["signed"] = ok("POST", f"/v1/visits/{vid}/sign", json={"version": v["version"]})
    me = ok("GET", "/v1/me")
    copies = {lang: ok("GET", f"/v1/visits/{vid}/copy?lang={lang}") for lang in me["languages"]}
    if len(shots["draft"]["lines"]) != len(ENGLISH):
        print("CHECK: the talk was cut into", len(shots["draft"]["lines"]), "lines; ENGLISH has", len(ENGLISH))
    names = {m["name"] for shot in shots.values() for m in shot["rx"]["medicines"]}
    known = [k for k in ok("GET", "/v1/medicines") if k["name"] in names]
    VISIT.write_text(json.dumps({"english": ENGLISH, "known": known, "seconds": round(took, 1), "shots": shots, "copies": copies}, ensure_ascii=False, indent=1), encoding="utf-8")
    ok("DELETE", f"/v1/visits/{vid}")
    print("saved", VISIT.stat().st_size // 1024, "KB; translated:", {k: x["translated"] for k, x in copies.items()})


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    {"talk": talk, "voice": lambda: asyncio.run(voice(rest)),
     "sarvam": lambda: asyncio.run(sarvam_words(rest[0] if rest else "")),
     "short": lambda: asyncio.run(voice(rest, WORDS.with_name("voice-words.json"), OUT.with_name("voice"))), "visit": lambda: visit(rest[0])}[what]()

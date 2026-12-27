"""Can it tell a pause from the end?   python benchmarks/turns.py make | test | live URL [en|hi|te|ta]

Every request is spoken in two pieces: the first trails off, as when a doctor thinks of the dose. The test puts 0.5 to 2 seconds
of silence between them, adds clinic noise, and counts how often the turn is ended too early and how long the wait is at the end.
"before" is the way it worked until now: 0.9 s below a loudness threshold in the page, or about 0.8 s for Google's detector.
"""
import asyncio
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "benchmarks")]
sys.stdout.reconfigure(encoding="utf-8")
from app.audio import turns

OUT = ROOT / "benchmarks" / "audio" / "turns"
ASKS = {
    "en": [("Hey Scribe, add Dolo", "six fifty, three times a day for three days"), ("Hey Scribe, the patient's name is", "Ravi Kumar, forty-five"), ("Hey Scribe, make the Pan forty", "twice a day before food"),
           ("Hey Scribe, call the next patient, and", "print the last one"), ("Hey Scribe, change the", "follow-up to five days")],
    "hi": [("हे स्क्राइब, इसमें Azithral", "पांच सौ, दिन में एक बार, तीन दिन जोड़ दो"), ("हे स्क्राइब, patient का नाम", "सुनीता है, उम्र बत्तीस"), ("हे स्क्राइब, अगले मरीज़ को", "बुला लो"),
           ("हे स्क्राइब, Dolo को", "दिन में दो बार कर दो"), ("हे स्क्राइब, पिछली बार इनको", "क्या दवाई दी थी")],
    "te": [("హే స్క్రైబ్, Dolo", "రోజుకి మూడు సార్లు చెయ్యి"), ("హే స్క్రైబ్, పేషెంట్ పేరు", "లక్ష్మి, వయసు ముప్పై రెండు"), ("హే స్క్రైబ్, నెక్స్ట్ పేషెంట్ ని", "పిలువు"),
           ("హే స్క్రైబ్, Pan ఫార్టీ ఉదయం", "ఖాళీ కడుపుతో ఐదు రోజులు యాడ్ చెయ్యి"), ("హే స్క్రైబ్, ఇంతకు ముందు ఏం", "మందులు ఇచ్చాను")],
    "ta": [("ஹே ஸ்கிரைப், Dolo", "ஒரு நாளைக்கு மூணு தடவை போடு"), ("ஹே ஸ்கிரைப், பேஷண்ட் பேரு", "முருகன், வயசு அம்பது"), ("ஹே ஸ்கிரைப், அடுத்த பேஷண்ட்ட", "கூப்பிடு"),
           ("ஹே ஸ்கிரைப், Pan forty காலையில", "சாப்பாட்டுக்கு முன்னாடி சேரு"), ("ஹே ஸ்கிரைப், போன தடவை இவருக்கு", "என்ன மருந்து குடுத்தேன்")],
}
VOICES = ["Charon", "Kore", "Puck", "Aoede", "Fenrir"]
PAUSES = [0.5, 1.0, 1.5, 2.0]


async def make() -> None:
    from make_tour import read
    OUT.mkdir(parents=True, exist_ok=True)
    gate = asyncio.Semaphore(4)

    async def one(name, text, voice, how):
        if (OUT / f"{name}.wav").exists():
            return
        async with gate:
            for _ in range(4):
                try:
                    x, said = await asyncio.wait_for(read(f"({how}) {text}", voice), 40)
                except Exception as e:  # noqa: BLE001 - tried again
                    print(name, type(e).__name__)
                    continue
                if len(x) > 8000:
                    y = np.interp(np.arange(0, len(x), 1.5), np.arange(len(x)), x).astype("<i2")
                    loud = np.where(np.abs(y) > 400)[0]
                    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
                        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
                        w.writeframes(y[max(0, loud[0] - 800) : loud[-1] + 800].tobytes())
                    return print(name, round(len(y) / 16000, 1), "s", said.strip()[:70])
            print("FAIL", name)
    await asyncio.gather(*(one(f"{lang}{i}{part}", text, VOICES[i], how) for lang, asks in ASKS.items() for i, pair in enumerate(asks)
                           for part, text, how in (("a", pair[0] + "…", "a doctor who stops in the middle of the sentence to think: the voice stays up, unfinished, do not say this note"),
                                                   ("b", pair[1], "a doctor finishing the sentence, natural and quick, do not say this note"))))


def load(name: str) -> np.ndarray:
    with wave.open(str(OUT / f"{name}.wav")) as w:
        return np.frombuffer(w.readframes(10**8), "<i2").astype(np.float32)


def noisy(x: np.ndarray, kind: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    if kind == "fan":
        n = np.cumsum(rng.normal(size=len(x)))
        n = n - np.convolve(n, np.ones(400) / 400, "same")
        return x + n / n.std() * 0.12 * x[np.abs(x) > 300].std()
    if kind == "talk":  # other people further away
        other = np.concatenate([load(f"{lang}{i}b") for lang in ("te", "en", "hi") for i in range(5)])
        other = np.tile(np.roll(other, int(rng.integers(len(other)))), 4)[: len(x)]
        return x + other * 0.10
    return x + rng.normal(size=len(x)) * 15


def before(x: np.ndarray) -> list[float]:
    """When the old way ended a turn, in seconds."""
    ends, last, spoken, quiet = [], [], 0, 0
    for k in range(0, len(x) - 1600, 1600):
        rms = float(np.sqrt(np.mean((x[k : k + 1600] / 32768) ** 2)))
        last = [*last[-59:], rms]
        heard = sorted(v for v in last if v > 1e-5)
        room = heard[int(len(heard) * 0.2)] if len(heard) > 10 else 0
        if rms > max(0.0012, 1.8 * room):
            spoken, quiet = spoken + 1, 0
        else:
            quiet += 1
            if spoken >= 3 and quiet == 9:
                ends.append(k / 16000 + 0.1)
                spoken = 0
    return ends


def now(x: np.ndarray, hold: float) -> list[float]:
    """When a request would be carried out: quiet for `hold` seconds, the model having been asked after 0.35 s and needing 0.8 s."""
    ear, ends = turns.Ear(), []
    pcm = x.clip(-32767, 32767).astype("<i2")
    for k in range(0, len(pcm) - 1600, 1600):
        ear.feed(pcm[k : k + 1600].tobytes())
        if ear.spoken >= turns.LEAST and ear.quiet >= max(hold, 0.35 + 0.8):
            ends.append(k / 16000 + 0.1)
            ear.reset()
    return ends


def one(job) -> tuple:
    lang, kind = job
    early, waits, n = {"before": 0, "now": 0}, {"before": [], "now": []}, 0
    for i in range(len(ASKS[lang])):
        a, b = load(f"{lang}{i}a"), load(f"{lang}{i}b")
        for p in PAUSES:
            n += 1
            x = noisy(np.concatenate([np.zeros(8000, np.float32), a, np.zeros(int(p * 16000), np.float32), b, np.zeros(16000 * 4, np.float32)]), kind, n)
            stop, over = (8000 + len(a)) / 16000, (8000 + len(a) + len(b)) / 16000 + p - 0.05
            # the first half: the model waits for more, or it is a bare medicine; both are held for 2.2 s. The whole: 1.2 s
            ends = {"before": before(x), "now": [e for e in now(x, 2.2) if e < over] + [e for e in now(x, 1.2) if e >= over]}
            for who, found in ends.items():
                early[who] += any(stop - 0.1 <= e < stop + p for e in found)
                after = [e - over for e in found if e >= over - 0.3]
                waits[who].append(after[0] if after else 9.9)
    return lang, kind, n, early, waits


def test() -> None:
    """The first halves here are all unfinished on purpose. What the model says about them is measured in semantic()."""
    from concurrent.futures import ProcessPoolExecutor
    print("language noise    cut off before  now     quiet until it acts, before  now (median, longest)")
    total = {"before": 0, "now": 0, "n": 0}
    with ProcessPoolExecutor(3) as pool:
        for lang, kind, n, early, waits in pool.map(one, [(x, k) for x in ASKS for k in ("quiet", "fan", "talk")]):
            total["n"] += n
            for who, value in early.items():
                total[who] += value
            w = {k: f"{np.median(v):.1f} {max(v):.1f}" for k, v in waits.items()}
            print(f"{lang:8} {kind:7} {early['before']:>5}/{n}   {early['now']:>5}/{n}       {w['before']:12} {w['now']:12}")
    print(total)


def live(base: str, only: str = "", pauses: tuple = (1.0, 1.8)) -> None:
    """Whole conversations in real time with a running copy of the app: python benchmarks/turns.py live URL [en]"""
    import json
    import time
    from concurrent.futures import ThreadPoolExecutor

    import live_check
    live_check.BASE = base
    from live_check import clinic, wait
    from websockets.exceptions import ConnectionClosed
    from websockets.sync.client import connect

    def patient():
        c = clinic()
        v = c.post("/v1/patients", json={"name": "Suresh", "age": 45, "sex": "M"}).json()
        c.post(f"/v1/visits/{v['id']}/text", json={"text": "Doctor: What is it?\nPatient: Fever for three days.\nDoctor: Take Dolo 650 twice a day for 3 days and Pan 40 every morning for 5 days."})
        wait(c, v["id"])
        return c, v["id"]

    def talk(job):
        c, vid, name, pause = job
        a, b = load(name + "a"), load(name + "b")
        x = noisy(np.concatenate([a, np.zeros(int(pause * 16000), np.float32), b, np.zeros(16000 * 9, np.float32)]), "quiet", 1).clip(-32767, 32767).astype("<i2").tobytes()
        half, over = len(a) / 16000, (len(a) + len(b)) / 16000 + pause - 0.05
        out, early, first, playing = [], [], None, False
        with connect(base.replace("http", "ws", 1) + f"/v1/assistant?sure=0&visit={vid}&recording=0", additional_headers={"cookie": c.headers["cookie"], "origin": base}, max_size=None) as ws:
            began = time.monotonic()
            for k in range(0, len(x), 3200):
                try:
                    ws.send(bytes(3200) if playing else x[k : k + 3200])
                    while True:
                        left = began + (k / 3200 + 1) * 0.1 - time.monotonic()
                        m = ws.recv(timeout=max(0.001, left))
                        t = time.monotonic() - began
                        m = {"type": "sound"} if isinstance(m, bytes) else json.loads(m)
                        if m["type"] in ("do", "changed", "sound", "read") or (m["type"] == "clip" and m["name"] != "moment"):
                            if t < half + pause:
                                early.append(m["type"])
                            elif first is None:
                                first = t - over
                        if m["type"] == "do":
                            out.append(m["action"])
                            ws.send(json.dumps({"type": "did", "id": m["id"], "ok": True}))
                        elif m["type"] in ("said", "read"):
                            said = m["text"]
                            out = [y for y in out if not y.startswith("“")] + [f"“{said}”"]
                        elif m["type"] == "clip":
                            out.append(f"[{m['name']}]")
                            ws.send(json.dumps({"type": "played", "clip": m["name"]}))
                        elif m["type"] == "turn":
                            ws.send(json.dumps({"type": "played", "asking": m["asking"]}))
                        elif m["type"] == "end":
                            return name, pause, early, first, out
                except TimeoutError:
                    pass
                except ConnectionClosed:
                    break
        return name, pause, early, first, out

    def language(lang):
        c, vid = patient()
        return [talk((c, vid, f"{lang}{i}", pauses[i % 2])) for i in range(5)]

    with ThreadPoolExecutor(4) as pool:
        rows = [r for part in pool.map(language, [x for x in ASKS if not only or x in only.split(",")]) for r in part]
    for name, pause, early, first, out in rows:
        print(f"{name} pause {pause}  {'CUT ' + str(early[:2]) if early else 'ok '}  answers after {'-' if first is None else f'{first:.1f} s'}  {' '.join(out)[:150]}")
    good = sorted(r[3] for r in rows if r[3] is not None)
    print(f"cut off: {sum(bool(r[2]) for r in rows)} of {len(rows)}; silent: {sum(r[3] is None for r in rows)}; first sign after the last word: {np.median(good):.1f} s typical, {good[-1]:.1f} s longest")


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    test() if what == "test" else live(*rest) if what == "live" else asyncio.run(make())

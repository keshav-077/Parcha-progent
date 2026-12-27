"""Invented consultations, real models, hard expectations.

    uv run python benchmarks/evaluate.py [--noise 10] [name ...]

`must` holds facts the prescription has to contain, `never` holds what must not appear, `raise` holds checks that
must be shown to the doctor. Expectations were written with the scripts, before the first run.
"""
import json
import re
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.providers import speech
from app.providers.llm import get_llm
from app.rx import checks, extract
from app.rx.work import for_audit, write

EXPECT = json.loads((ROOT / "benchmarks" / "expected.json").read_text(encoding="utf-8"))


def med(m) -> str:
    return " ".join([m.name, m.generic, m.strength, m.pattern, m.frequency, m.food, m.duration, m.action, m.dose, m.note]).lower()


def judge(name: str, rx, found) -> list[str]:
    want, wrong = EXPECT[name], []
    page = {k: " ; ".join(i.text for i in getattr(rx, k)).lower() for k in ("complaints", "history", "findings", "diagnosis", "tests", "advice", "allergies")}
    page["vitals"] = " ".join(f"{v.name} {v.value}" for v in rx.vitals).lower()
    page["follow_up"] = f"{rx.follow_up.text} {rx.follow_up.date}".lower()
    page["medicines"] = " ; ".join(med(m) for m in rx.medicines)
    for part, patterns in want.get("must", {}).items():
        wrong += [f"{part}: missing /{p}/ in “{page[part][:110]}”" for p in patterns if not re.search(p, page[part])]
    for drug, patterns in want.get("medicine", {}).items():
        rows = [med(m) for m in rx.medicines if re.search(drug, med(m))]
        wrong += [f"medicine {drug} missing"] if not rows else [f"{drug}: missing /{p}/ in “{rows[0]}”" for p in patterns if not re.search(p, rows[0])]
    if "count" in want and len(rx.medicines) != want["count"]:
        wrong.append(f"{len(rx.medicines)} medicines, expected {want['count']}: {[m.name for m in rx.medicines]}")
    for part, patterns in want.get("never", {}).items():
        wrong += [f"{part}: has forbidden /{p}/" for p in patterns if re.search(p, page[part])]
    shown = " ; ".join(c.message for c in found).lower()
    wrong += [f"doctor not warned: /{p}/" for p in want.get("raise", []) if not re.search(p, shown)]
    return wrong


def one(name: str, noise_db: float | None):
    pcm = wave.open(str(ROOT / "benchmarks" / "audio" / f"{name}.wav")).readframes(10**9)
    if noise_db is not None:  # a fan and a waiting room: low rumble plus babble made of other recordings
        x, rng = np.frombuffer(pcm, "<i2").astype(float), np.random.default_rng(7)
        others = [np.frombuffer(wave.open(str(p)).readframes(10**9), "<i2").astype(float) for p in sorted((ROOT / "benchmarks" / "audio").glob("*.wav")) if p.stem != name][:4]
        babble = sum(np.resize(np.roll(o, 16000 * i), x.size) for i, o in enumerate(others))
        rumble = np.convolve(rng.normal(size=x.size), np.ones(60) / 60, "same")
        mix = babble / babble.std() + rumble / rumble.std()
        x = x + mix / mix.std() * x.std() / 10 ** (noise_db / 20)
        pcm = np.clip(x, -32768, 32767).astype("<i2").tobytes()
    t0 = time.monotonic()
    lines, model = speech.transcribe(pcm, [])
    t1 = time.monotonic()
    rx, lines, worries, unresolved = write(lines, {"name": "Test", "age": EXPECT[name].get("age"), "sex": EXPECT[name].get("about", "  ")[-1]}, None)
    t2 = time.monotonic()
    findings = extract.audit(get_llm("audit"), lines, for_audit(rx, worries))
    found = checks.run(rx, lines, findings, EXPECT[name].get("age"), **unresolved)
    return name, judge(name, rx, found), rx, found, lines, (round(t1 - t0, 1), round(t2 - t1, 1), round(time.monotonic() - t2, 1)), model


if __name__ == "__main__":
    args = sys.argv[1:]
    noise = float(args.pop(args.index("--noise") + 1)) if "--noise" in args else None
    names = [a for a in args if a in EXPECT] or list(EXPECT)
    passed, results = 0, []
    with ThreadPoolExecutor(4) as pool:
        for name, wrong, rx, found, lines, took, model in pool.map(lambda n: one(n, noise), names):
            passed += not wrong
            must = [c.message for c in found if c.level == "must"]
            print(f"{'PASS' if not wrong else 'FAIL'} {name}  listen {took[0]}s, write {took[1]}s, check {took[2]}s  [{model}]")
            for w in wrong:
                print("     ✗", w)
            for m in must:
                print("     ! must:", m)
            results.append({"name": name, "wrong": wrong, "seconds": took, "must": must, "look": [c.message for c in found if c.level == "look"], "rx": rx.model_dump(exclude_defaults=True), "lines": [f"{x.speaker} {x.role}: {x.text}" for x in lines]})
    print(f"\n{passed} of {len(names)} passed" + (f" with noise at {noise:g} dB" if noise is not None else ""))
    out = ROOT / "benchmarks" / "results"
    out.mkdir(exist_ok=True)
    (out / f"visits-{time.strftime('%Y%m%d-%H%M%S')}{'-noise' if noise is not None else ''}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

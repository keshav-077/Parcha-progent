"""How much of what was said reaches the page? Six full role-played consultations with public transcripts.

    uv run python benchmarks/coverage.py [--audio] [name ...]

Transcripts and audio: Fareez et al. (CC0) and PriMock57 (CC BY 4.0), in data/ (not in git). The facts were written down
from the transcripts before the first run. `never` = said about someone else, denied, or not said. Shows the first draft,
and the page after the coverage check, because that check has to earn its place.
"""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.audio.journal import decode_to_pcm
from app.providers import speech
from app.rx import cover, person, work
from app.rx.schema import Line

CASES = {
    "osce-CAR0001": {
        "person": {"age": 39, "sex": "M"},
        "facts": ["chest pain", "left", "sharp", "last night|8 hours", "lying|laying|lay down", "deep breath|inspiration|breathing in", r"[78]( |/|-|–).*10|severe", "light.?headed|dizz",
                  "breath|dyspn", "racing|palpitation", "neck.*sw[eo]ll|sw[eo]ll.*neck", "furniture", r"no\b.*fever", r"no\b.*cough", r"no\b.*(nausea|vomit)", "pack", "10.*15 years|15 years", "cannabis|marijuana",
                  "alcohol|drinks", "10 drinks|10 .*week|1.*2.*day", "father.*(heart attack|infarct)", "45", "father.*cholesterol|cholesterol.*father", "immuni|vaccin", "accountant", "alone|by himself|by themsel|lives by"],
        "never": [r"father.*stroke", r"(?<!no )(?<!or )(?<!no recent )(?<!, )surgery\b", "cocaine use"]},
    "osce-RES0207": {
        "person": {},
        "facts": ["breath|dyspn", "morning|3 hours", "dry cough", r"37\.4", "seizure", "last night", "epilep", "keppra|levetiracetam", "miss|forgot", r"no\b.*chest pain", r"no\b.*(vomit|nausea)",
                  r"no\b.*sore throat", "mother.*epilep|epilep.*mother|mom", "wine|alcohol", "(does not|never|non).?.?smok|no.*smok", "accountant", "daughter", "smell|taste"],
        "never": [r"\b16\b"]},
    "pm57-d1c01": {
        "person": {},
        "facts": ["diarr|loose", "3 days", "watery", "6.*7|7 times", "left", "cramp", "weak|letharg", "vomit", "appetite", r"no\b.*blood", "take.?away|chinese|restaurant", "asthma", "inhaler", "accountant",
                  "(does not|non|never|no).*smok", "(does not|non|no).*(alcohol|drink)", "gastroenteritis", "paracetamol", "dioralyte|rehydration|ors", "stool", "fluid|hydrat", "rest|time off", "3.*4 days|review|better", "child.*vomit|vomit.*child"],
        "never": ["stop inhaler"]},
    "pm57-d2c03": {
        "person": {"name": "Mary Richards", "age": 40},
        "facts": ["hearing", "left", "numb", "3 weeks", "ringing|tinnitus", "dizz", "jaw|ear", r"no\b.*(discharge)", r"no\b.*(vision|visual)", r"no\b.*swallow", r"no\b.*fever", "polyp", "spray", "renn",
                  "labyrinthitis", "latex", "brother.*neurofibro|neurofibro.*brother", "jockey", "bell'?s palsy|facial palsy", "neurological exam|physical exam|examination|face.to.face|clinic", "today"],
        "never": ["(?<!brother: )(?<!brother has )(?<!brother had )^neurofibromatosis"]},
    "pm57-d3c06": {
        "person": {"name": "Jonathan Irving", "age": 46},
        "facts": ["breath|dyspn", "wasp|sting", "15 min", "lip", "ting", "tight", "blotch|rash", "eczema", "penicillin", "antihistamine", "ambulance|hospital|emergency", "anaphyla", "sinusitis"],
        "never": ["wheez(?!e? ?not).*\\+"]},
    "pm57-d4c05": {
        "person": {"name": "Roberto Mendoza", "age": 48},
        "facts": ["diarr|loose", "3 days", "abdominal pain|tummy|stomach", "vomit", "belly button|umbil|cent", "asthma", "inhaler", r"no\b.*blood", r"no\b.*chest pain", "father.*(cancer|bowel)", "gastroenteritis", "fluid|water", "stay (at )?home|rest at home|home",
                  "sweat", "GP|review|worse"],
        "never": ["nkda allergy", "allerg.*inhaler"]},
}


def page(rx) -> list[str]:
    return [x.text for n in (*cover.LISTS, "allergies") for x in getattr(rx, n)] + [f"{v.name} {v.value} {v.unit}" for v in rx.vitals] + [
        f"{m.name} {m.generic} {m.strength} {m.note} {m.frequency}" for m in rx.medicines] + [rx.follow_up.text]


def score(case, rx):
    text = page(rx)
    found = [f for f in case["facts"] if any(re.search(f, t, re.IGNORECASE) for t in text) or re.search(f, " ; ".join(text), re.IGNORECASE)]
    return [f for f in case["facts"] if f not in found], [n for n in case["never"] if any(re.search(n, t, re.IGNORECASE) for t in text)]


def one(name: str, audio: bool):
    case, t0 = CASES[name], time.monotonic()
    if audio:
        kept = ROOT / "benchmarks" / "audio" / f"heard-{name}.json"  # recognised once, so that writing can be compared like with like
        if not kept.exists():
            lines, _ = speech.transcribe(decode_to_pcm((ROOT / "data" / "audio" / f"{name}.mp3").read_bytes(), 1800), [])
            kept.write_text(json.dumps([x.model_dump() for x in lines]), encoding="utf-8")
        lines = [Line.model_validate(x) for x in json.loads(kept.read_text(encoding="utf-8"))]
    else:
        lines = []
        for raw in (ROOT / "data" / "references" / f"{name}_reference_transcript.txt").read_text(encoding="utf-8").splitlines():
            who, _, said = raw.partition(":")
            if said.strip():
                lines.append(Line(n=len(lines) + 1, speaker=who[0], text=said.strip()))
    t1 = time.monotonic()
    return name, case, work.whole(lines, {"name": person.WALK_IN, "age": None, "sex": ""}), [round(t1 - t0, 1), round(time.monotonic() - t1, 1)]


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if a in CASES] or list(CASES)
    totals = [0, 0, 0]
    with ThreadPoolExecutor(3) as pool:
        for name, case, d, took in pool.map(lambda n: one(n, "--audio" in sys.argv), names):
            who, new = d["said"], d["new"]
            (a, _), (b, bad) = score(case, d["first"]), score(case, d["rx"])
            size = len(case["facts"])
            totals = [totals[0] + size, totals[1] + size - len(a), totals[2] + size - len(b)]
            wrong = {k: v for k, v in case["person"].items() if who.get(k) != v}
            print(f"\n{name}: first draft {size - len(a)}/{size}, after the check {size - len(b)}/{size}  seconds to hear, to write and check {took}")
            print("   patient:", who, f"  WRONG, expected {wrong}" if wrong else "")
            print("   still missing:", b, "\n   FORBIDDEN:" if bad else "", bad or "")
            print("   added:", [t for t in page(new) if t.strip()], new.allergy_status, "| doubts:", [x.message[:90] for x in d["doubts"]])
            print("   doctor has to answer:", [c.message[:110] for c in d["found"] if c.level == "must"])
            if "-v" in sys.argv:
                print("   PAGE", *page(d["rx"]), sep="\n      ")
    print(f"\nFacts on the page: first draft {totals[1]} of {totals[0]}, after the coverage check {totals[2]} of {totals[0]}")

"""Uses a running copy of the app the way a clinic would: python benchmarks/live_check.py https://the-link
Everything it creates (invented patients only) is deleted at the end."""
import json
import re
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.api.auth import COOKIE, CSRF

BASE = sys.argv[1].rstrip("/")
RECORDINGS = {"te-fever": (30, r"paracetamol|dolo|calpol"), "hi-allergy-trap": (40, r"augmentin")}
TWO = ("Doctor: Tell me.\nPatient: Cough for three days.\nDoctor: Take Ascoril syrup 5 ml three times a day for five days.\nPatient: Thank you doctor.\n"
       "Doctor: Next patient please. Come, sit. What happened?\nPatient: Doctor, my sugar is high, I am diabetic.\nDoctor: Start Metformin 500 twice a day after food for one month.")

SMOKER = ("Doctor: Your name and age?\nPatient: My name is Ravi Kumar, 45, male.\nDoctor: What is the problem?\nPatient: Cough for two weeks.\nDoctor: Do you smoke?\nPatient: Ten a day for twenty years.\n"
          "Doctor: Alcohol?\nPatient: Whisky, twice a week.\nDoctor: Anything in the family?\nPatient: My father had a heart attack at 50.\nDoctor: Get a chest X-ray and come back in three days.")


def clinic() -> httpx.Client:
    c = httpx.Client(base_url=BASE, headers={CSRF: "1"}, timeout=60)
    r = c.post("/v1/open")
    r.raise_for_status()
    c.headers["cookie"] = f"{COOKIE}={r.cookies.get(COOKIE) or re.search(COOKIE + '=([^;]+)', r.headers['set-cookie'])[1]}"
    return c


def talk(c, clip: str) -> tuple[list[str], str]:
    """Say a recorded request to Scribe. Returns what it asked the page to do, and what it said."""
    pcm = wave.open(str(ROOT / "benchmarks" / "audio" / f"{clip}.wav")).readframes(10**8) + bytes(16000 * 2 * 12)
    asked, said, sound = [], "", 0
    with connect(BASE.replace("http", "ws", 1) + "/v1/assistant?sure=0", additional_headers={"cookie": c.headers["cookie"], "origin": BASE}, max_size=None) as ws:
        for at in range(0, len(pcm), 3200):
            try:
                ws.send(pcm[at : at + 3200])
                while True:
                    m = ws.recv(timeout=0.09)
                    if isinstance(m, bytes):
                        sound += len(m)
                        continue
                    m = json.loads(m)
                    if m["type"] == "do":
                        asked.append(m["action"])
                        ws.send(json.dumps({"type": "did", "id": m["id"], "ok": True}))
                    said = m["text"] if m["type"] in ("said", "read") else said
                    if m["type"] == "turn":
                        ws.send(json.dumps({"type": "played", "asking": False}))
                    if m["type"] == "end":
                        return asked, f"{said} ({sound / 48000:.0f} s of speech)"
            except TimeoutError:
                pass
            except ConnectionClosed:
                break
    return asked, said


def wait(c, vid, limit=100):
    began = time.monotonic()
    while time.monotonic() - began < limit:
        v = c.get(f"/v1/visits/{vid}").json()
        if v["state"] not in ("working",) and not v["checking"]:
            return v, time.monotonic() - began
        time.sleep(1)
    raise TimeoutError(v["state"])


def main() -> int:
    mine, other, results, made = clinic(), clinic(), [], []

    def check(name, ok, detail=""):
        results.append(bool(ok))
        print("PASS" if ok else "FAIL", name, detail)

    def new(name, age):
        v = mine.post("/v1/patients", json={"name": name, "age": age}).json()
        made.append(v["id"])
        return v["id"]

    def spoken(name):
        vid = new(name, RECORDINGS[name][0])
        with (ROOT / "benchmarks" / "audio" / f"{name}.wav").open("rb") as f:
            mine.post(f"/v1/visits/{vid}/upload", files={"file": (f"{name}.wav", f, "audio/wav")}).raise_for_status()
        return name, *wait(mine, vid)

    try:
        health = mine.get("/healthz").json()
        check("services configured", all(health.values()), str(health))
        page = mine.get("/")
        check("page loads", page.status_code == 200 and "<div id=\"root\"" in page.text)
        engine = mine.get("/wake/sherpa-onnx-wasm-kws-main.wasm")
        check("wake word engine is served", engine.status_code == 200 and engine.content[:4] == b"\0asm", f"{len(engine.content) / 1e6:.0f} MB")
        asked, answer = talk(mine, "wake-waiting")
        check("Scribe answers a spoken question aloud", not asked and re.search("(?i)wait|no one|nobody|patient", answer), answer)
        asked, _ = talk(mine, "wake-start")
        check("Scribe understands a request in ordinary words", asked == ["start"], str(asked))
        with ThreadPoolExecutor(2) as pool:
            done = {n: (v, t) for n, v, t in pool.map(spoken, RECORDINGS)}
        for n, (v, took) in done.items():
            names = json.dumps((v["rx"] or {}).get("medicines", [])).lower()
            check(f"recording {n}", v["state"] == "ready" and re.search(RECORDINGS[n][1], names), f"{took:.0f} s, second look: {v.get('second_look')}, error: {v['error']}")
        risky = done["hi-allergy-trap"][0]
        check("allergy raised", any(c["id"].startswith("allergy:") for c in risky["checks"]))
        check("signing blocked by the allergy", mine.post(f"/v1/visits/{risky['id']}/sign", json={"version": risky["version"]}).status_code == 409)
        check("another clinic cannot open it", other.get(f"/v1/visits/{risky['id']}").status_code == 404)

        vid = new("Two in one", 45)
        mine.post(f"/v1/visits/{vid}/text", json={"text": TWO}).raise_for_status()
        v, _ = wait(mine, vid)
        check("two patients kept apart", v.get("two_patients") and "metformin" not in json.dumps(v["rx"]).lower())

        vid = new("Walk-in patient", None)
        mine.post(f"/v1/visits/{vid}/text", json={"text": SMOKER}).raise_for_status()
        v, _ = wait(mine, vid)
        who, history = v["patient"], json.dumps((v["rx"] or {}).get("history", [])).lower()
        check("spoken name, age and sex filled", (who["name"], who["age"], who["sex"]) == ("Ravi Kumar", 45, "M"), str([who["name"], who["age"], who["sex"]]))
        check("smoking, alcohol and family history on the page", all(re.search(w, history) for w in ("smok", "alcohol|drink|whisk", "father")), f"second reading added {v.get('added')}")

        vid = new("Simple", 45)
        mine.post(f"/v1/visits/{vid}/text", json={"text": TWO.split("Doctor: Next")[0] + "\nDoctor: Any allergies?\nPatient: No allergies."}).raise_for_status()
        v, _ = wait(mine, vid)
        must = [c for c in v["checks"] if c["level"] == "must" and c["id"] not in v["ok"]]
        if must:
            print("     questions answered as fine:", [c["message"] for c in must])
            v = mine.put(f"/v1/visits/{vid}/rx", json={"version": v["version"], "rx": v["rx"], "ok": [c["id"] for c in must]}).json()
        signed = mine.post(f"/v1/visits/{vid}/sign", json={"version": v["version"]})
        check("simple visit signs", signed.status_code == 200 and signed.json()["state"] == "signed", signed.text[:200] if signed.status_code != 200 else "")
        copy = mine.get(f"/v1/visits/{vid}/copy", params={"lang": "te"})
        check("Telugu patient copy", copy.status_code == 200 and re.search("[ఀ-౿]", copy.text))
    finally:
        for vid in made:
            mine.delete(f"/v1/visits/{vid}")
    print(f"\n{sum(results)} of {len(results)} passed on {BASE}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())

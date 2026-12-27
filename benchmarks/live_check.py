"""Uses a running copy of the app the way a clinic would: python benchmarks/live_check.py https://the-link
Everything it creates (invented patients only) is deleted at the end."""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.api.auth import COOKIE, CSRF

BASE = sys.argv[1].rstrip("/")
RECORDINGS = {"te-fever": (30, r"paracetamol|dolo|calpol"), "hi-allergy-trap": (40, r"augmentin")}
TWO = ("Doctor: Tell me.\nPatient: Cough for three days.\nDoctor: Take Ascoril syrup 5 ml three times a day for five days.\nPatient: Thank you doctor.\n"
       "Doctor: Next patient please. Come, sit. What happened?\nPatient: Doctor, my sugar is high, I am diabetic.\nDoctor: Start Metformin 500 twice a day after food for one month.")


def clinic() -> httpx.Client:
    c = httpx.Client(base_url=BASE, headers={CSRF: "1"}, timeout=60)
    r = c.post("/v1/open")
    r.raise_for_status()
    c.headers["cookie"] = f"{COOKIE}={r.cookies.get(COOKIE) or re.search(COOKIE + '=([^;]+)', r.headers['set-cookie'])[1]}"
    return c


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

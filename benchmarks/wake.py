"""How often does the shipped wake word engine hear "Hey Scribe", in a real browser?

    uv run --with playwright python benchmarks/wake.py http://localhost:8010 sound.wav [starts.json]

sound.wav: 16 kHz mono. starts.json: [[name, second], ...], where each "Hey Scribe" begins; leave it out for ordinary talk, where
every wake is a false alarm. Results are in memory.md, section 11.
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PLAY = """async () => {
  const x = new Int16Array((await (await fetch('/sound.wav')).arrayBuffer()).slice(44)), w = new Worker('/wake/worker.js'), out = [], sure = [];
  await new Promise((ok, no) => { w.onmessage = (e) => e.data === 'ready' ? ok() : no(e.data); w.onerror = (e) => no(e.message); });
  let at = 0;
  let caught;
  w.onmessage = (e) => e.data === 'pong' ? caught() : e.data?.name ? 0 : (e.data === 'sure' ? sure : out).push(at / 16000);
  const began = performance.now(), last = Math.min(x.length, LIMIT);
  for (at = 0; at + 1600 <= last; at += 1600) {
    w.postMessage(x.slice(at, at + 1600).buffer);
    w.postMessage('ping');
    await new Promise((r) => { caught = r; });
  }
  return [out, sure, last / 960000, last / 16 / (performance.now() - began)];
}"""

if __name__ == "__main__":
    base, sound, starts = sys.argv[1], Path(sys.argv[2]).resolve(), json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv) > 3 and sys.argv[3] != "-" else []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.route("**/sound.wav", lambda r: r.fulfill(path=sound, content_type="audio/wav"))
        page.goto(base)
        wakes, sure, minutes, speed = page.evaluate(PLAY.replace("LIMIT", sys.argv[4] if len(sys.argv) > 4 else "1e12"))
        browser.close()
    heard = [n for n, a in starts if any(a <= t <= a + 3.5 for t in wakes)]
    at_once = sum(any(a <= t <= a + 4 for t in sure) for _, a in starts)
    print(f"instant tone: {at_once} of {len(starts)}, wrongly {len(sure) - at_once}")
    print(f"heard {len(heard)} of {len(starts)}, missed {[n for n, _ in starts if n not in heard]}, false alarms {len(wakes) - len(heard)} in {minutes:.1f} minutes, {speed:.0f} times faster than real time")

import { ArrowLeft, ArrowRight, Volume2, VolumeX } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, pretend, type Copy, type Known, type Row, type State, type Visit } from "./api";
import type { Turn } from "./Talk";
import saved from "./tour-visit.json";
import words from "./tour-words.json";

// The tour runs on the app itself. While it runs, the app is shown one made-up visit instead of the clinic's own data:
// what the app really wrote from an acted talk, saved by benchmarks/make_tour.py. Nothing is sent or changed.
const data = saved as unknown as { english: string[]; known: Known[]; shots: Record<"draft" | "signed", Visit>; copies: Record<string, Copy> };
const { draft, signed } = data.shots;
type Place = "home" | "waiting" | "recording" | "ready" | "signed";
let place: Place = "home";
const now = () => Date.now() / 1000;
const person = (name: string, age: number, sex: string) => ({ id: `tour-${name}`, name, age, sex, phone: "" });
const NOBODY = { ...draft.patient, name: "Walk-in patient", age: null };

function example(): Visit {
  const base = { ...(place === "signed" ? signed : draft), id: `tour-${place}`, token: 2, created_at: now() - 300, signed_at: place === "signed" ? now() : null };
  if (place === "waiting" || place === "recording") return { ...base, state: place, patient: NOBODY, rx: null, checks: [], lines: [], filled: [], last: null };
  return { ...base, state: place === "signed" ? "signed" : "ready", has_audio: false };
}
function rows(): Row[] {
  const row = (id: string, token: number, state: State, patient: Row["patient"]): Row => ({ id, token, state, patient, signed_at: state === "signed" ? now() : null, created_at: now() - 600 });
  const v = example();
  return [row("tour-1", 1, "signed", person("Lakshmi", 32, "F")), place === "home" ? row("tour-2", 2, "ready", draft.patient) : row(v.id, 2, v.state, v.patient), row("tour-3", 3, "waiting", person("Meena", 28, "F"))];
}
export const turns: Turn[] = draft.lines.map((l, i) => ({ key: `${l.n}`, text: l.text, english: data.english[i], done: true, at: l.end ?? 0 }));
export const heard = { name: draft.patient.name, age: draft.patient.age };
export function begin() {
  place = "home";
  pretend.current = (method, url) => {
    if (method === "GET") {
      if (url === "/v1/day") return { visits: rows() };
      if (url === "/v1/medicines") return data.known;
      if (url.includes("/copy?lang=")) return data.copies[url.split("lang=")[1]] ?? data.copies.en;
      if (url.startsWith("/v1/visits/tour-")) return example();
    }
    throw new ApiError(400, "TOUR", "This is only an example.");
  };
}
export const end = () => { pretend.current = null; };

const ALL: [id: keyof typeof words, place: Place, target: string, title: string][] = [
  ["scribe", "home", ".scribe .call", "Hey Scribe, your voice assistant"],
  ["new", "home", ".rail > button.ink", "New patient"],
  ["today", "home", ".rail > ol", "Today's patients"],
  ["slip", "home", ".slip", "Patient details"],
  ["walkin", "home", ".counter > button.plain", "Start without a name"],
  ["mic", "waiting", ".mic", "Start listening"],
  ["ways", "waiting", ".other-ways", "Other ways to begin"],
  ["samples", "waiting", ".samples", "Made-up samples"],
  ["feed", "recording", ".feed", "Live words"],
  ["name", "recording", ".who .name", "Name and age, filled in"],
  ["private", "recording", ".bar .hush", "Private"],
  ["finish", "recording", ".bar button.ink", "Finish"],
  ["page", "ready", ".work > .sheet", "The prescription"],
  ["checks", "ready", ".side .checks", "Checks"],
  ["allergy", "ready", ".checks li.danger", "Allergy warning"],
  ["missing", "ready", ".checks li.must:not(.danger)", "Something nobody said"],
  ["change", "ready", ".side .say", "Tell it what to change"],
  ["said", "ready", ".side .talk", "What was said"],
  ["sign", "ready", ".signbar", "Sign"],
  ["actions", "signed", ".actions", "Print and share"],
  ["copy", "signed", ".papers > div:last-child", "The patient's copy"],
  ["register", "home", ".rail-foot a", "Today's register"],
  ["clinic", "home", ".rail-foot button.letter", "Clinic and letterhead"],
  ["again", "home", ".rail-foot button.again", "Take the tour again"],
];
const NARROW = window.matchMedia("(max-width:820px)").matches; // a phone does not show the talk beside the page
const STEPS = ALL.filter(([id]) => !(NARROW && id === "said"));
interface Box { x: number; y: number; w: number; h: number }
const GAP = 14, PAD = 8, EDGE = 12;

/** One box around one thing at a time, on the app itself, with a few words beside it. */
export default function Guide({ onPlace, onDone }: { onPlace: (id: string | null) => void; onDone: () => void }) {
  const [at, setAt] = useState(0);
  const [box, setBox] = useState<Box | null>(null);
  const [spot, setSpot] = useState<{ left: number; top: number } | null>(null);
  const [muted, setMuted] = useState(false);
  const [blocked, setBlocked] = useState(false); // the browser wants a tap before it plays sound
  const [id, where, target, title] = STEPS[at];
  const last = at === STEPS.length - 1;
  const audio = useRef<HTMLAudioElement>(null!);
  audio.current ??= new Audio();
  const bubble = useRef<HTMLDivElement>(null);
  const next = useRef<HTMLButtonElement>(null);

  const say = useCallback((name: string) => {
    const a = audio.current;
    a.pause();
    a.src = `/tour/${name}.mp3`;
    a.play().then(() => setBlocked(false)).catch((e) => { if ((e as Error).name === "NotAllowedError") setBlocked(true); });
  }, []);
  useEffect(() => { audio.current.muted = muted; }, [muted]);
  useEffect(() => { const a = audio.current; return () => { a.pause(); a.removeAttribute("src"); }; }, []);
  useEffect(() => { say(id); next.current?.focus({ preventScroll: true }); }, [id, say]);

  useEffect(() => {
    if (place !== where) { place = where; onPlace(where === "home" ? null : `tour-${where}`); }
  }, [where, onPlace]);

  // Find the thing, bring it into view once, then follow it: the page may still be loading or moving.
  useEffect(() => {
    let shown: Element | null = null;
    const look = () => {
      const el = [...document.querySelectorAll(target)].find((e) => e.getClientRects().length > 0) ?? null;
      if (el !== shown) {
        shown = el;
        el?.scrollIntoView({ block: el.getBoundingClientRect().height > window.innerHeight * 0.6 ? "start" : "center", behavior: "instant" });
      }
      const r = el?.getBoundingClientRect();
      const x = r && Math.max(4, r.left - PAD), y = r && Math.max(4, r.top - PAD);
      const bar = target === ".signbar" ? null : document.querySelector(".signbar"), floor = bar ? bar.getBoundingClientRect().top : window.innerHeight; // the page runs on under the bar
      const b = r ? { x: x!, y: y!, w: Math.min(window.innerWidth - 4, r.right + PAD) - x!, h: Math.min(floor - 4, r.bottom + PAD) - y! } : null;
      setBox((old) => (old && b && Math.abs(old.x - b.x) + Math.abs(old.y - b.y) + Math.abs(old.w - b.w) + Math.abs(old.h - b.h) < 1 ? old : b));
    };
    look();
    const t = window.setInterval(look, 100);
    return () => window.clearInterval(t);
  }, [target, at]);

  // The words go where there is room: under, over, right, left, or else at the far end of the screen.
  useLayoutEffect(() => {
    const el = bubble.current;
    if (!el) return;
    const W = window.innerWidth, H = window.innerHeight, w = el.offsetWidth, h = el.offsetHeight;
    const fit = (v: number, max: number) => Math.max(EDGE, Math.min(v, max - EDGE));
    if (!box) return setSpot({ left: (W - w) / 2, top: (H - h) / 2 });
    const left = fit(box.x + box.w / 2 - w / 2, W - w), top = fit(box.y + box.h / 2 - h / 2, H - h);
    if (box.y + box.h + GAP + h + EDGE <= H) setSpot({ left, top: box.y + box.h + GAP });
    else if (box.y - GAP - h >= EDGE) setSpot({ left, top: box.y - GAP - h });
    else if (box.x + box.w + GAP + w + EDGE <= W) setSpot({ left: box.x + box.w + GAP, top });
    else if (box.x - GAP - w >= EDGE) setSpot({ left: box.x - GAP - w, top });
    else setSpot({ left: W - w - EDGE, top: box.y + box.h / 2 < H / 2 ? H - h - EDGE : EDGE });
  }, [box, at, blocked]);

  const go = (n: number) => { if (n >= STEPS.length) onDone(); else if (n >= 0) setAt(n); };
  const keys = useRef<(e: KeyboardEvent) => void>(() => undefined);
  keys.current = (e) => { if (e.key === "ArrowRight") go(at + 1); else if (e.key === "ArrowLeft") go(at - 1); else if (e.key === "Escape") onDone(); };
  useEffect(() => { const key = (e: KeyboardEvent) => keys.current(e); window.addEventListener("keydown", key); return () => window.removeEventListener("keydown", key); }, []);

  return (
    <div className={box ? "guide" : "guide bare"}>
      {box && <div className="guide-box" style={{ left: box.x, top: box.y, width: box.w, height: box.h }} />}
      <div className="guide-words" role="dialog" aria-modal="true" aria-labelledby="guide-title" ref={bubble} style={spot ?? { visibility: "hidden" }}>
        <header><h2 id="guide-title">{title}</h2><span>{at + 1} of {STEPS.length}</span></header>
        <p aria-live="polite">{words[id].text}</p>
        {blocked && !muted && <button className="hear" onClick={() => say(id)}><Volume2 size={17} /> Play Scribe's voice</button>}
        <footer>
          <button className="plain" onClick={onDone}>{last ? "Close" : "Skip tour"}</button>
          <button className="plain" onClick={() => { setMuted(!muted); if (muted) say(id); }} aria-pressed={muted} aria-label={muted ? "Turn the voice on" : "Turn the voice off"}>{muted ? <VolumeX size={18} /> : <Volume2 size={18} />}</button>
          <button onClick={() => go(at - 1)} disabled={at === 0} aria-label="Back"><ArrowLeft size={18} /></button>
          <button className="ink" ref={next} onClick={() => go(at + 1)}>{last ? "Start using Parcha" : <>Next <ArrowRight size={18} /></>}</button>
        </footer>
      </div>
    </div>
  );
}

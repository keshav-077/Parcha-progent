import { Check as Tick, ChevronDown, LoaderCircle, Mic, Play, SendHorizontal, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Check, Choice, Known, Medicine, Rx, Visit } from "./api";
import { FREQ, timing } from "./Paper";

interface Props {
  visit: Visit; rx: Rx; known: Known[]; picked: number[]; onPick: (n: number[]) => void; onChange: (rx: Rx, ok?: string[]) => void;
  onSplit: (use: "first" | "second" | "all" | "move") => Promise<void>;
  onSay: (body: { text: string } | FormData) => Promise<{ heard: string; changed: number; question: string }>;
}
const ROLE: Record<string, string> = { doctor: "Doctor", patient: "Patient", attendant: "Family", staff: "Staff" };

function Fix({ c, m, known, fix }: { c: Check; m: Medicine; known: Known[]; fix: (patch: Partial<Medicine>) => void }) {
  if (c.field === "strength") {
    const options = known.find((k) => k.name.toLowerCase() === m.name.toLowerCase())?.strengths ?? known.find((k) => k.name === m.generic)?.strengths ?? [];
    return <>{options.slice(0, 5).map((s) => <button key={s} onClick={() => fix({ strength: s })}>{s}</button>)}</>;
  }
  if (c.field === "frequency" && c.id.startsWith("frequency")) return <>{FREQ.map(([p, , l]) => <button key={p} title={l} onClick={() => fix(timing(p))}>{p}</button>)}</>;
  if (c.field === "duration" && c.id.startsWith("duration:")) return <>{["3 days", "5 days", "7 days", "1 month"].map((d) => <button key={d} onClick={() => fix({ duration: d })}>{d}</button>)}</>;
  return null;
}

/** Apply a one-tap answer: remove what was not meant, release what was held. */
export function answer(rx: Rx, c: Choice): Rx {
  const next = { ...rx };
  for (const part of ["complaints", "history", "allergies", "findings", "diagnosis", "tests", "advice", "medicines"] as const) {
    (next as Record<string, unknown>)[part] = (rx[part] as { id: string; held?: boolean }[]).filter((x) => !c.drop.includes(x.id)).map((x) => (c.keep.includes(x.id) ? { ...x, held: false } : x));
  }
  next.vitals = rx.vitals.filter((v) => !c.drop.includes(`vital:${v.name}`)).map((v) => (c.keep.includes(`vital:${v.name}`) ? { ...v, held: false } : v));
  if (!next.allergies.length && rx.allergies.length) next.allergy_status = "not_asked";
  return next;
}

export default function Side({ visit, rx, known, picked, onPick, onChange, onSay, onSplit }: Props) {
  const open = visit.checks.filter((c) => !visit.ok.includes(c.id) || !c.can_confirm);
  const [moving, setMoving] = useState(false);
  const split = async (use: "first" | "second" | "all" | "move") => { setMoving(true); await onSplit(use); setMoving(false); };
  const must = open.filter((c) => c.level === "must");
  const look = open.filter((c) => c.level === "look" && !["allergies", "diagnosis"].includes(c.target)); // those two are marked on the sheet itself
  const [text, setText] = useState("");
  const [state, setState] = useState<"" | "rec" | "busy">("");
  const [reply, setReply] = useState("");
  const [problem, setProblem] = useState("");
  const tape = useRef<MediaRecorder | null>(null);
  const player = useRef<HTMLAudioElement | null>(null);
  const talk = useRef<HTMLDivElement>(null);
  const left = visit.lines.filter((l) => l.left_out);

  useEffect(() => { talk.current?.querySelector(".on")?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }, [picked]);
  useEffect(() => () => { tape.current?.stream.getTracks().forEach((t) => t.stop()); player.current?.pause(); }, []);

  async function say(body: { text: string } | FormData) {
    setState("busy");
    setReply("");
    setProblem("");
    try {
      const r = await onSay(body);
      setReply(r.question || (r.changed ? `Done. ${r.changed} change${r.changed > 1 ? "s" : ""} made for “${r.heard}”` : `Nothing changed for “${r.heard}”`));
      setText("");
    } catch (e) { setProblem((e as Error).message); }
    setState("");
  }
  async function record() {
    if (state === "rec") { tape.current?.stop(); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const r = new MediaRecorder(stream);
      const parts: Blob[] = [];
      r.ondataavailable = (e) => parts.push(e.data);
      r.onstop = () => { stream.getTracks().forEach((t) => t.stop()); const form = new FormData(); form.append("file", new Blob(parts, { type: r.mimeType }), "say"); void say(form); };
      tape.current = r;
      r.start();
      setState("rec");
    } catch { setProblem("The microphone is not available. Type the change instead."); }
  }
  function play(lines: number[]) {
    const at = visit.lines.filter((l) => lines.includes(l.n) && l.start !== null && l.end !== null);
    if (!at.length) return;
    const start = Math.max(0, at[0].start! - 0.3);
    player.current?.pause();
    player.current = new Audio(`/v1/visits/${visit.id}/audio?start=${start}&end=${Math.min(start + 58, at[at.length - 1].end! + 0.4)}`);
    player.current.play().catch(() => setProblem("The recording is no longer available."));
  }
  const confirm = (c: Check) => onChange(rx, [...visit.ok, c.id]);
  const row = (c: Check) => {
    const m = rx.medicines.find((x) => x.id === c.target);
    const fix = (patch: Partial<Medicine>) => onChange({ ...rx, medicines: rx.medicines.map((x) => (x.id === c.target ? { ...x, ...patch, by: "doctor" } : x)) });
    return (
      <li key={c.id} className={c.level + (c.id.startsWith("allergy:") ? " danger" : "")}>
        <p>{c.message}</p>
        <div className="fixes">
          {c.id.startsWith("next_patient:") && <>
            <button disabled={moving} onClick={() => void split("move")}>Move the second part to a new patient</button>
            <button disabled={moving} onClick={() => void split("first")}>Keep only the first part</button>
            <button disabled={moving} onClick={() => void split("second")}>{visit.patient.name} is the second part</button>
            <button disabled={moving} onClick={() => void split("all")}>It is all one patient</button></>}
          {c.id.startsWith("wrong_slip:") && <button disabled={moving} onClick={() => void split("all")}>Yes, it is about {visit.patient.name}</button>}
          {c.choices.map((x) => <button key={x.label} onClick={() => onChange(answer(rx, x))}>{x.label}</button>)}
          {m && <Fix c={c} m={m} known={known} fix={fix} />}
          {m && c.level === "must" && ["allergy", "allergy_rel", "duplicate", "two_nsaid", "pair", "condition", "child", "not_doctor"].some((k) => c.id.startsWith(`${k}:`)) && <button onClick={() => onChange({ ...rx, medicines: rx.medicines.filter((x) => x.id !== m.id) })}>Remove {m.name}</button>}
          {c.can_confirm && c.level === "must" && <button className="fine" onClick={() => confirm(c)}><Tick size={14} /> {c.id.startsWith("allergy:") ? "Give it anyway" : "It is fine"}</button>}
          {c.lines.length > 0 && <button className="link" onClick={() => onPick(c.lines)}>What was said</button>}
        </div>
      </li>
    );
  };

  return (
    <aside className="side noprint" aria-label="Checks and conversation">
      <section className="checks" aria-live="polite">
        <h2>{must.length ? `Needs you (${must.length})` : "Nothing for you to do"}{visit.checking && <span><LoaderCircle size={13} className="spin" /> second reading</span>}</h2>
        {visit.second_look === "unavailable" && <p className="quiet">The second check could not run this time. Please read the prescription closely.</p>}
        {(visit.lost ?? 0) >= 1 && <p className="note">About {Math.round(visit.lost!)} seconds of the recording were lost. Something may be missing.</p>}
        {(visit.added ?? 0) > 0 && <p className="quiet">The second reading added {visit.added} thing{visit.added! > 1 ? "s" : ""} the first one missed.</p>}
        <ul>{must.map(row)}</ul>
        {look.length > 0 && <details><summary>For your information ({look.length}) <ChevronDown size={14} /></summary><ul>{look.map(row)}</ul></details>}
      </section>

      <form className="say" onSubmit={(e) => { e.preventDefault(); if (text.trim()) void say({ text }); }}>
        <label htmlFor="say">Tell it what to change</label>
        <div><button type="button" className={state === "rec" ? "rec" : ""} onClick={() => void record()} disabled={state === "busy"} aria-label={state === "rec" ? "Stop and apply" : "Say the change"}>{state === "rec" ? <Square size={16} fill="currentColor" /> : <Mic size={17} />}</button>
          <input id="say" value={text} disabled={state !== ""} onChange={(e) => setText(e.target.value)} placeholder={state === "rec" ? "Listening… press again to apply" : state === "busy" ? "Changing…" : "Dolo twice a day, add Pan 40 for 5 days"} />
          <button disabled={state !== "" || !text.trim()} aria-label="Apply">{state === "busy" ? <LoaderCircle size={16} className="spin" /> : <SendHorizontal size={16} />}</button></div>
        {reply && <p role="status">{reply}</p>}{problem && <p className="bad" role="alert">{problem}</p>}
      </form>

      {visit.worries.length > 0 && <section className="worry"><h2>On the patient's mind</h2><p>{visit.worries.map((w) => w.text).join(". ")}</p><small>Not printed. A word about it may help them.</small></section>}

      {visit.lines.length > 0 && (
        <section className="talk">
          <h2>What was said {picked.length > 0 && visit.has_audio && <button className="link" onClick={() => play(picked)}><Play size={13} /> Play this part</button>}</h2>
          <div ref={talk}>
            {visit.lines.filter((l) => !l.left_out).map((l, i, all) => (
              <p key={l.n} className={`${l.role} ${picked.includes(l.n) ? "on" : ""}`} onClick={() => { onPick([l.n]); if (visit.has_audio) play([l.n]); }}>
                {all[i - 1]?.speaker !== l.speaker || all[i - 1]?.role !== l.role ? <b>{ROLE[l.role] ?? "Someone"}</b> : null}{l.text}</p>))}
          </div>
          {left.length > 0 && <details><summary>Left out: {left.length} line{left.length > 1 ? "s" : ""} not about this patient <ChevronDown size={14} /></summary>{left.map((l) => <p key={l.n} className="quiet">{l.text}<small>{l.left_out}</small></p>)}</details>}
        </section>
      )}
    </aside>
  );
}

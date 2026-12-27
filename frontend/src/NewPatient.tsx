import { ArrowRight, Mic } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { about, get, post, type Patient, type Spoken, type Visit } from "./api";

/** Three seconds at the counter: name, age, sex, Enter. */
export default function NewPatient({ first, spoken, ears, onEars, onAdded }: { first: boolean; spoken?: Spoken; ears: boolean; onEars: () => void; onAdded: (v: Visit) => void }) {
  const [name, setName] = useState("");
  const [age, setAge] = useState("");
  const [sex, setSex] = useState("");
  const [phone, setPhone] = useState("");
  const [never, setNever] = useState(false);
  const [found, setFound] = useState<Patient[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLInputElement>(null);

  useEffect(() => box.current?.focus(), []);
  useEffect(() => { // "Hey Scribe, next patient…": the slip fills while it is being said
    if (!spoken) return;
    if (spoken.name) setName(spoken.name);
    if (spoken.age !== undefined && spoken.age !== null) setAge(String(spoken.age));
    if (spoken.sex) setSex(spoken.sex);
    if (spoken.phone) setPhone(spoken.phone);
  }, [spoken]);
  useEffect(() => {
    const q = name.trim() || phone.trim();
    if (q.length < 2) { setFound([]); return; }
    const t = window.setTimeout(() => void get<Patient[]>(`/v1/patients?q=${encodeURIComponent(q)}`).then(setFound).catch(() => undefined), 180);
    return () => window.clearTimeout(t);
  }, [name, phone]);

  async function run(fn: () => Promise<Visit>) {
    setBusy(true);
    setError("");
    try { onAdded(await fn()); } catch (e) { setError((e as Error).message); setBusy(false); }
  }
  const add = (who: string) => run(() => post<Visit>("/v1/patients", { name: who, age: age === "" ? null : Number(age), sex, phone: phone.trim(), no_recording: never }));

  return (
    <section className="counter">
      <h1>{first ? "Who is your first patient?" : "Who is next?"}</h1>
      {ears ? <p className="aloud">Say <b>“Hey Scribe, next patient Ravi Kumar, 45, male”</b> and start talking. Or type it here.</p>
        : <button className="aloud" onClick={onEars}><Mic size={20} /> <span><b>Start OPD, hands-free</b><small>One tap in the morning. Then “Hey Scribe, next patient…” does the rest.</small></span></button>}
      <form className={spoken && Object.keys(spoken).length ? "slip filling" : "slip"} onSubmit={(e) => { e.preventDefault(); if (name.trim()) void add(name); }}>
        <label className="wide">Name<input ref={box} value={name} maxLength={80} autoComplete="off" onChange={(e) => setName(e.target.value)} /></label>
        <label className="short">Age<input value={age} inputMode="decimal" onChange={(e) => setAge(e.target.value.replace(/[^\d.]/g, "").slice(0, 5))} /></label>
        <fieldset><legend>Sex</legend>{[["M", "Male"], ["F", "Female"], ["O", "Other"]].map(([v, l]) => (
          <button type="button" key={v} aria-pressed={sex === v} onClick={() => setSex(sex === v ? "" : v)}>{l}</button>))}</fieldset>
        <label>Phone <span>optional, for WhatsApp</span><input value={phone} inputMode="tel" maxLength={20} autoComplete="off" onChange={(e) => setPhone(e.target.value)} /></label>
        <label className="tick"><input type="checkbox" checked={never} onChange={(e) => setNever(e.target.checked)} /> Does not want to be recorded</label>
        <button className="ink big" disabled={busy || !name.trim()}>Call in <ArrowRight size={18} /></button>
      </form>
      {error && <p className="note bad" role="alert">{error}</p>}
      {found.length > 0 && (
        <div className="found">
          <h2>Been here before?</h2>
          {found.map((p) => (
            <button key={p.id} disabled={busy} onClick={() => void run(() => post<Visit>("/v1/visits", { patient_id: p.id }))}>
              <b>{p.name}</b> <span>{[about(p), p.phone].filter(Boolean).join(" · ")}</span><ArrowRight size={16} />
            </button>
          ))}
        </div>
      )}
      <button className="plain" disabled={busy} onClick={() => void add("Walk-in patient")}>Start without a name and fill it later</button>
      {first && (
        <ol className="how">
          <li><b>Talk as you normally do.</b> Telugu, Hindi, Tamil, English or a mix. The words appear as you speak.</li>
          <li><b>Press finish.</b> The prescription is written in seconds. Anything not said, like a missing dose, is highlighted instead of guessed.</li>
          <li><b>Sign and print.</b> The patient also gets a copy in their own language.</li>
        </ol>
      )}
    </section>
  );
}

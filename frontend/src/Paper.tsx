import { CornerDownLeft, Plus, Printer, PrinterX, X } from "lucide-react";
import { useState } from "react";
import { about, niceDate, type Check, type Item, type Known, type ListName, type Me, type Medicine, type Rx, type Visit } from "./api";
import Letterhead from "./Letterhead";

interface Props {
  rx: Rx; visit: Visit; me: Me; known: Known[]; open: Check[]; onChange: (rx: Rx) => void; onPick: (lines: number[]) => void;
  onRepeat: () => void; onClinic: () => void;
}
export const FREQ: [string, string, string][] = [["1-0-0", "OD", "Morning"], ["0-0-1", "HS", "Night"], ["1-0-1", "BD", "Morning, night"], ["1-1-1", "TDS", "3 times"], ["1-1-1-1", "QID", "4 times"], ["SOS", "SOS", "If needed"]];
const FOOD: [string, string][] = [["", "—"], ["after", "after food"], ["before", "before food"], ["with", "with food"], ["empty_stomach", "empty stomach"]];
const WORD: Record<string, string> = { OD: "once a day", SOS: "SOS", STAT: "now, once", WEEKLY: "weekly", ALTERNATE_DAYS: "alternate days", BD: "twice a day", TDS: "3 times a day", QID: "4 times a day", HS: "at night", OTHER: "" };
let made = 0;
export const newId = () => `n${Date.now().toString(36)}${made++}`;

/** Typed timing -> code. "1-0-1", "bd", "sos" and "weekly" all work. */
export function timing(text: string): { frequency: string; pattern: string } {
  const t = text.trim();
  if (/^[\d.½]+(-[\d.½]+){2,3}$/.test(t)) {
    const n = t.split("-").filter((x) => x !== "0").length;
    return { pattern: t, frequency: t === "0-0-1" ? "HS" : ["", "OD", "BD", "TDS", "QID"][n] ?? "OTHER" };
  }
  const code = ({ od: "OD", bd: "BD", bid: "BD", tds: "TDS", tid: "TDS", qid: "QID", hs: "HS", sos: "SOS", prn: "SOS", stat: "STAT", weekly: "WEEKLY", "alternate days": "ALTERNATE_DAYS" } as Record<string, string>)[t.toLowerCase()];
  const pattern = ({ BD: "1-0-1", TDS: "1-1-1", QID: "1-1-1-1", HS: "0-0-1" } as Record<string, string>)[code ?? ""] ?? "";
  return { frequency: code ?? (t ? "OTHER" : ""), pattern: code ? pattern : t.slice(0, 20) };
}
export const timingText = (m: Medicine) => m.pattern || WORD[m.frequency] || "";

function Grow({ value, onChange, ...rest }: { value: string; onChange: (v: string) => void } & Omit<React.TextareaHTMLAttributes<HTMLTextAreaElement>, "onChange" | "value">) {
  return <textarea rows={1} value={value} maxLength={600} onChange={(e) => onChange(e.target.value.replace(/\n/g, " "))} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} {...rest} />;
}

export default function Paper({ rx, visit, me, known, open, onChange, onPick, onRepeat, onClinic }: Props) {
  const [time, setTime] = useState<Record<string, string>>({}); // timing being typed
  const mark = (target: string, field = "") => {
    const c = open.find((x) => x.target === target && (!field || x.field === field || (!x.field && field === "name")));
    return c ? (c.level === "must" ? "must" : "look") : "";
  };
  const med = (id: string, patch: Partial<Medicine>) => onChange({ ...rx, medicines: rx.medicines.map((m) => (m.id === id ? { ...m, ...patch, by: "doctor" } : m)) });

  function list(name: ListName, title: string, hint: string) {
    const items = rx[name];
    const set = (next: Item[]) => onChange({ ...rx, [name]: next });
    return (
      <section className={`part ${name} ${mark(name)}`}>
        <h3>{title}</h3>
        <ul>
          {items.map((i) => (
            <li key={i.id} className={`${mark(i.id)} ${i.held ? "held" : ""} ${i.quiet ? "quieted" : ""}`} title={i.added ? "Found on the second reading" : undefined}>
              <Grow value={i.text} aria-label={title} autoFocus={i.by === "doctor" && !i.text} onFocus={() => onPick(i.lines)}
                onChange={(text) => set(items.map((x) => (x.id === i.id ? { ...x, text, by: "doctor" } : x)))} onBlur={() => { if (!i.text.trim()) set(items.filter((x) => x.id !== i.id)); }} />
              {(name === "history" || name === "complaints") && <button className={i.quiet ? "x off" : "x"} aria-label={i.quiet ? `Print ${i.text}` : `Do not print ${i.text}`} title={i.quiet ? "In the record only, not on the printed paper. Tap to print it" : "Printed. Tap to keep it in the record only"} onClick={() => set(items.map((x) => (x.id === i.id ? { ...x, quiet: !i.quiet } : x)))}>{i.quiet ? <PrinterX size={14} /> : <Printer size={14} />}</button>}
              <button className="x" aria-label={`Remove ${i.text}`} onClick={() => set(items.filter((x) => x.id !== i.id))}><X size={14} /></button>
            </li>
          ))}
          <li className="add"><button onClick={() => set([...items, { id: newId(), text: "", lines: [], by: "doctor" }])}><Plus size={13} /> {items.length ? "Add" : hint}</button></li>
        </ul>
      </section>
    );
  }

  return (
    <article className="sheet" aria-label="Prescription">
      <Letterhead me={me} onEdit={onClinic} />
      <div className="patient-line"><b>{visit.patient.name}</b><span>{about(visit.patient) || "Age not filled"}</span><span>No. {visit.token}</span><span>{niceDate(new Date(visit.created_at * 1000 + 19800000).toISOString().slice(0, 10))}</span></div>

      <div className={`allergies ${rx.allergy_status} ${open.some((c) => c.target === "allergies") ? "look" : ""}`}>
        <b>Allergies</b>
        {rx.allergies.map((a) => (
          <span key={a.id} className="chip" onMouseEnter={() => onPick(a.lines)}>{a.text}{a.reaction ? ` (${a.reaction.toLowerCase()})` : ""}
            <button aria-label={`Remove allergy ${a.text}`} onClick={() => { const left = rx.allergies.filter((x) => x.id !== a.id); onChange({ ...rx, allergies: left, allergy_status: left.length ? "known" : "not_asked" }); }}><X size={12} /></button></span>))}
        {!rx.allergies.length && <button className="chip none" aria-pressed={rx.allergy_status === "none"} onClick={() => onChange({ ...rx, allergy_status: rx.allergy_status === "none" ? "not_asked" : "none" })}>{rx.allergy_status === "none" ? "No known allergies" : "Not asked. Tap if none"}</button>}
        <input placeholder="+ add" aria-label="Add an allergy" size={8} onKeyDown={(e) => { const text = e.currentTarget.value.trim(); if (e.key === "Enter" && text) { onChange({ ...rx, allergy_status: "known", allergies: [...rx.allergies, { id: newId(), text, reaction: "", lines: [], by: "doctor" } as Item] }); e.currentTarget.value = ""; } }} />
      </div>

      <div className={`vitals ${mark("vitals")}`}>
        {["BP", "Pulse", "Temp", "SpO2", "Weight", "Sugar"].concat(rx.vitals.map((v) => v.name).filter((n) => !["BP", "Pulse", "Temp", "SpO2", "Weight", "Sugar"].includes(n))).map((n) => {
          const v = rx.vitals.find((x) => x.name === n);
          const unit = v?.unit || ({ BP: "mmHg", Pulse: "/min", Temp: "°F", SpO2: "%", Weight: "kg", Sugar: "mg/dL" } as Record<string, string>)[n] || "";
          return (
            <label key={n} className={v?.held ? "held" : v?.value ? "" : "empty"}>{n}
              <input value={v?.value ?? ""} maxLength={30} onFocus={() => onPick(v?.lines ?? [])} style={{ width: `${Math.max(3, (v?.value ?? "").length + 1)}ch` }}
                onChange={(e) => onChange({ ...rx, vitals: [...rx.vitals.filter((x) => x.name !== n), ...(e.target.value ? [{ name: n, value: e.target.value, unit, lines: [], by: "doctor" as const }] : [])] })} />
              {v?.value && <small>{unit}</small>}</label>
          );
        })}
      </div>

      <div className="columns">
        <div className="left">
          {list("complaints", "Complaints", "Add a complaint")}
          {list("history", "History", "Add past illness or medicines")}
          {list("findings", "On examination", "Add a finding")}
          {list("tests", "Tests", "Add a test")}
        </div>
        <div className="right">
          {list("diagnosis", "Diagnosis", "Write the diagnosis")}
          <section className="part rx">
            <h3 className="rx-sign" aria-label="Medicines">℞</h3>
            <datalist id="known">{known.map((k) => <option key={k.name} value={k.name}>{k.generic}</option>)}</datalist>
            <ol>
              {rx.medicines.map((m) => {
                const k = known.find((x) => x.name.toLowerCase() === m.name.toLowerCase());
                return (
                  <li key={m.id} className={`med ${m.held ? "held" : ""} ${m.action} ${mark(m.id) && !["strength", "frequency", "duration"].some((f) => mark(m.id, f)) ? mark(m.id) : ""}`} onFocus={() => onPick(m.lines)}>
                    <div className="line1">
                      <input className={`drug ${mark(m.id, "name")}`} list="known" value={m.name} placeholder="Medicine" aria-label="Medicine" maxLength={120} autoFocus={!m.name && m.by === "doctor"}
                        onChange={(e) => { const hit = known.find((x) => x.name.toLowerCase() === e.target.value.toLowerCase()); med(m.id, { name: e.target.value, generic: hit ? hit.generic || hit.name : "" }); }} />
                      <input className={`strength ${mark(m.id, "strength")}`} value={m.strength} placeholder="strength" aria-label="Strength" list={k?.strengths.length ? `s-${m.id}` : undefined} maxLength={40} onChange={(e) => med(m.id, { strength: e.target.value })} />
                      {k?.strengths.length ? <datalist id={`s-${m.id}`}>{k.strengths.map((s) => <option key={s} value={s} />)}</datalist> : null}
                      <select className={`tag ${m.action}`} value={m.action} aria-label="New, continue or stop" onChange={(e) => med(m.id, { action: e.target.value as Medicine["action"] })}>
                        <option value="new">new</option><option value="continue">continue</option><option value="change">changed</option><option value="stop">STOP</option></select>
                      <button className="x" aria-label={`Remove ${m.name || "medicine"}`} onClick={() => onChange({ ...rx, medicines: rx.medicines.filter((x) => x.id !== m.id) })}><X size={15} /></button>
                    </div>
                    {m.generic && m.generic.toLowerCase() !== m.name.toLowerCase() && <small className="generic">{m.generic}</small>}
                    {m.action !== "stop" && (
                      <div className="line2">
                        <input className={`when ${mark(m.id, "frequency")}`} list="when" value={time[m.id] ?? timingText(m)} placeholder="how often" aria-label="How often, for example 1-0-1" maxLength={20}
                          onChange={(e) => setTime({ ...time, [m.id]: e.target.value })}
                          onBlur={(e) => { if (time[m.id] !== undefined && e.target.value !== timingText(m)) med(m.id, timing(e.target.value)); const { [m.id]: _, ...rest } = time; setTime(rest); }} />
                        <select value={m.food} aria-label="Food" onChange={(e) => med(m.id, { food: e.target.value })}>{FOOD.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
                        <input className={`days ${mark(m.id, "duration")}`} list="days" value={m.duration} placeholder={m.frequency === "SOS" ? "—" : "how long"} aria-label="How long" maxLength={60} onChange={(e) => med(m.id, { duration: e.target.value })} />
                      </div>
                    )}
                    {(m.note || m.dose) && <Grow className="extra" value={[m.dose, m.note].filter(Boolean).join("; ")} aria-label="Instructions" onChange={(v) => med(m.id, { dose: "", note: v })} />}
                  </li>
                );
              })}
            </ol>
            <datalist id="when">{FREQ.map(([p, , l]) => <option key={p} value={p}>{l}</option>)}<option value="STAT">Once, now</option><option value="weekly" /><option value="alternate days" /></datalist>
            <datalist id="days">{["3 days", "5 days", "7 days", "10 days", "2 weeks", "1 month", "3 months"].map((d) => <option key={d} value={d} />)}</datalist>
            <div className="row">
              <button className="addmed" onClick={() => onChange({ ...rx, medicines: [...rx.medicines, { id: newId(), name: "", generic: "", form: "", strength: "", dose: "", frequency: "", pattern: "", food: "", duration: "", note: "", action: "new", heard: "", lines: [], by: "doctor" }] })}><Plus size={15} /> Add a medicine</button>
              {visit.last && visit.last.rx.medicines.length > 0 && <button className="addmed" onClick={onRepeat}><CornerDownLeft size={15} /> Repeat medicines from {niceDate(visit.last.date).split(",").slice(1).join(",").trim()}</button>}
            </div>
          </section>
          {list("advice", "Advice", "Add advice")}
          <section className="part follow"><h3>Come back</h3>
            <div><Grow value={rx.follow_up.text} placeholder="When to return" aria-label="When to return" onFocus={() => onPick(rx.follow_up.lines)} onChange={(text) => onChange({ ...rx, follow_up: { ...rx.follow_up, text, by: "doctor" } })} />
              <input type="date" value={rx.follow_up.date} aria-label="Return date" onChange={(e) => onChange({ ...rx, follow_up: { ...rx.follow_up, date: e.target.value, by: "doctor" } })} />
              {rx.follow_up.date && new Date(`${rx.follow_up.date}T00:00`).getDay() === 0 && <small className="sunday">That is a Sunday</small>}</div>
          </section>
        </div>
      </div>
    </article>
  );
}

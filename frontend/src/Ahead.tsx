import type { Rx, Spoken } from "./api";
import { timingText } from "./Paper";

export interface Early { rx: Rx; seconds: number; another: boolean; patient?: Spoken }

/** The page as it stands while they are still talking. Read only: it is checked and signed after Finish. */
export default function Ahead({ early, writing, onFinish }: { early: Early | null; writing: boolean; onFinish: () => void }) {
  if (!early) return writing ? <aside className="ahead"><h2>Writing what was said so far…</h2></aside> : null;
  const { rx } = early;
  const rows: [string, string[]][] = [
    ["Complaints", rx.complaints.map((i) => i.text)], ["History", rx.history.map((i) => i.text)], ["Allergies", rx.allergy_status === "none" ? ["None known"] : rx.allergies.map((a) => a.text)],
    ["Vitals", rx.vitals.map((v) => `${v.name} ${v.value} ${v.unit}`.trim())], ["On examination", rx.findings.map((i) => i.text)], ["Diagnosis", rx.diagnosis.map((i) => i.text)],
    ["Medicines", rx.medicines.map((m) => [m.action === "stop" ? "STOP" : "", m.name, m.strength, timingText(m), m.duration].filter(Boolean).join(" "))],
    ["Tests", rx.tests.map((i) => i.text)], ["Advice", rx.advice.map((i) => i.text)], ["Come back", rx.follow_up.text ? [rx.follow_up.text] : []],
  ];
  return (
    <aside className="ahead" aria-label="Prescription so far">
      <h2>So far {writing && <small>updating…</small>}</h2>
      {early.another && <p className="note">It sounds like another patient has started. <button className="link" onClick={onFinish}>Finish this one</button></p>}
      {rows.filter(([, items]) => items.length).map(([title, items]) => <section key={title} className={title === "Medicines" ? "strong" : ""}><h3>{title}</h3><ul>{items.map((t, i) => <li key={i}>{t}</li>)}</ul></section>)}
      <p className="quiet">It keeps updating when you pause. Finish to check and sign.</p>
    </aside>
  );
}

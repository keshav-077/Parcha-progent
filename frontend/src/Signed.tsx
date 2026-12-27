import { ClipboardCopy, FileJson, MessageCircle, Moon, Pencil, Printer, Sun, Sunrise, Sunset } from "lucide-react";
import { useEffect, useState } from "react";
import { about, get, niceDate, type Copy, type Me, type Rx, type Visit } from "./api";
import Letterhead from "./Letterhead";
import { timingText } from "./Paper";

interface Props { visit: Visit; me: Me; printNow: boolean; onPrinted: () => void; onEdit: () => void; onNext: () => void; onClinic: () => void }
/** What the doctor asks Scribe to do with the signed slip. `done` goes back to Scribe. */
export interface Shared { language?: string; done: boolean }
const ICON = [Sunrise, Sun, Sunset, Moon];

function Rows({ title, items }: { title: string; items: string[] }) {
  return items.length ? <section className="p-part"><h3>{title}</h3><p>{items.join("; ")}</p></section> : null;
}

function Printed({ rx, visit, me }: { rx: Rx; visit: Visit; me: Me }) {
  const caps = (s: string) => (me.profile.capitals ? s.toUpperCase() : s);
  const food: Record<string, string> = { before: "before food", after: "after food", with: "with food", empty_stomach: "empty stomach" };
  return (
    <article className="sheet print">
      {(me.profile.doctor || me.profile.clinic) && <Letterhead me={me} />}
      <div className="patient-line"><b>{visit.patient.name}</b><span>{about(visit.patient)}</span>{visit.patient.phone && <span>{visit.patient.phone}</span>}<span>No. {visit.token}</span><span>{niceDate(new Date((visit.signed_at ?? visit.created_at) * 1000 + 19800000).toISOString().slice(0, 10))}</span></div>
      {rx.allergies.length > 0 && <p className="p-allergy">ALLERGIC TO {rx.allergies.map((a) => a.text.toUpperCase()).join(", ")}</p>}
      {rx.vitals.length > 0 && <p className="p-vitals">{rx.vitals.map((v) => `${v.name} ${v.value} ${v.unit}`.trim()).join("   ")}</p>}
      <Rows title="Complaints" items={rx.complaints.filter((i) => !i.quiet).map((i) => i.text)} />
      <Rows title="History" items={rx.history.filter((i) => !i.quiet).map((i) => i.text).concat(rx.allergy_status === "none" ? ["No known allergies"] : [])} />
      <Rows title="On examination" items={rx.findings.map((i) => i.text)} />
      <Rows title="Diagnosis" items={rx.diagnosis.map((i) => i.text)} />
      {rx.medicines.length > 0 && (
        <section className="p-rx"><h3>℞</h3>
          <table><tbody>{rx.medicines.map((m, i) => {
            const same = !m.generic || m.generic.toLowerCase() === m.name.toLowerCase();
            return (
              <tr key={m.id} className={m.action}><td>{i + 1}.</td>
                <td><b>{caps(same ? m.name : m.generic)} {m.strength}</b>{!same && <span>({m.name})</span>}{(m.dose || m.note) && <small>{[m.dose, m.note].filter(Boolean).join("; ")}</small>}</td>
                {m.action === "stop" ? <td colSpan={3}><b>STOP</b></td> : <><td className="num">{timingText(m)}</td><td>{food[m.food] ?? ""}</td><td className="num">{m.duration}</td></>}</tr>
            );
          })}</tbody></table>
        </section>
      )}
      <Rows title="Tests" items={rx.tests.map((i) => i.text)} />
      <Rows title="Advice" items={rx.advice.map((i) => i.text)} />
      {(rx.follow_up.text || rx.follow_up.date) && <section className="p-part"><h3>Come back</h3><p>{[rx.follow_up.text, rx.follow_up.date && `(${niceDate(rx.follow_up.date)})`].filter(Boolean).join(" ")}</p></section>}
      <footer className="p-sign"><span>{(visit.signed_number ?? 1) > 1 ? `Corrected copy ${visit.signed_number}` : ""}</span><div><i />{me.profile.doctor || "Signature"}{me.profile.reg_no && <small>Reg. No. {me.profile.reg_no}</small>}</div></footer>
    </article>
  );
}

function PatientCopy({ copy, visit, me }: { copy: Copy; visit: Visit; me: Me }) {
  const w = copy.words;
  return (
    <article className="sheet print copy" lang={copy.language}>
      <header className="copy-head"><b>{visit.patient.name}</b><span>{[me.profile.doctor, me.profile.phone].filter(Boolean).join(" · ")}</span></header>
      {copy.medicines.length > 0 && <h2>{w.medicines}</h2>}
      <ol>{copy.medicines.map((m, i) => (
        <li key={i} className={m.stop ? "stop" : ""}>
          <h3>{m.title}</h3>
          <div className="slots">{[w.morning, w.noon, w.evening, w.night].map((label, n) => { const Icon = ICON[n]; const v = m.slots[label]; return v ? <span key={label}><Icon size={22} aria-hidden="true" /><b>{v}</b>{label}</span> : null; })}</div>
          <p>{[m.how, m.days].filter(Boolean).join(" · ")}</p>{m.note && <p>{m.note}</p>}
        </li>))}</ol>
      {copy.tests.length > 0 && <><h2>{w.tests}</h2><ul>{copy.tests.map((t) => <li key={t}>{t}</li>)}</ul></>}
      {copy.advice.length > 0 && <><h2>{w.advice}</h2><ul>{copy.advice.map((t) => <li key={t}>{t}</li>)}</ul></>}
      {(copy.follow_up || copy.date) && <><h2>{w.come_back}</h2><p className="back">{[copy.follow_up, copy.date && niceDate(copy.date)].filter(Boolean).join(" · ")}</p></>}
      <footer>{w.doubt}</footer>
    </article>
  );
}

export default function Signed({ visit, me, printNow, onPrinted, onEdit, onNext, onClinic }: Props) {
  const rx = visit.rx!;
  const [lang, setLang] = useState(rx.language in me.languages ? rx.language : "en");
  const [copy, setCopy] = useState<Copy | null>(null);
  const [say, setSay] = useState("");

  useEffect(() => {
    setCopy(null);
    get<Copy>(`/v1/visits/${visit.id}/copy?lang=${lang}`).then(setCopy).catch((e) => setSay(e.message));
  }, [visit.id, visit.signed_number, lang]);
  useEffect(() => {
    if (!printNow || (me.profile.print_patient_copy && !copy)) return;
    onPrinted();
    window.setTimeout(() => window.print(), 80);
  }, [printNow, copy, me.profile.print_patient_copy, onPrinted]);

  const digits = visit.patient.phone.replace(/\D/g, "");
  const wa = copy && `https://wa.me/${digits ? (digits.length === 10 ? `91${digits}` : digits) : ""}?text=${encodeURIComponent(copy.message)}`;

  useEffect(() => {
    const share = (e: Event) => {
      const ask = (e as CustomEvent<Shared>).detail;
      if (ask.language) { if (ask.language in me.languages) { setLang(ask.language); ask.done = true; } }
      else if (wa) ask.done = !!window.open(wa, "_blank", "noopener"); // most browsers want a real tap for this
    };
    window.addEventListener("scribe-share", share);
    return () => window.removeEventListener("scribe-share", share);
  }, [wa, me.languages]);

  return (
    <div className="signed">
      <div className="actions noprint">
        <span className="stamp">Signed {new Date((visit.signed_at ?? 0) * 1000).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}</span>
        <button className="ink" onClick={() => window.print()}><Printer size={17} /> Print</button>
        {wa && <a className="button" href={wa} target="_blank" rel="noreferrer"><MessageCircle size={17} /> WhatsApp</a>}
        <button onClick={() => void get<{ text: string }>(`/v1/visits/${visit.id}/note`).then((n) => navigator.clipboard.writeText(n.text)).then(() => setSay("Clinical note (SOAP) copied.")).catch(() => setSay("Could not copy the note."))}><ClipboardCopy size={17} /> Copy note</button>
        <a className="button" href={`/v1/visits/${visit.id}/fhir`} download><FileJson size={17} /> FHIR</a>
        <button onClick={onEdit}><Pencil size={16} /> Correct it</button>
        <button className="ink next" onClick={onNext}>Next patient</button>
        {say && <p role="status">{say}</p>}
      </div>
      {!me.profile.reg_no && <button className="note noprint" onClick={onClinic}>Your registration number is missing from the letterhead. Add it before giving this to a patient.</button>}
      {(visit.late ?? 0) > 0 && <button className="note noprint" onClick={onEdit}>The second reading finished after you signed and found {visit.late} more thing{visit.late! > 1 ? "s" : ""}. Tap to add {visit.late! > 1 ? "them" : "it"} and sign again.</button>}
      <div className="papers">
        <Printed rx={rx} visit={visit} me={me} />
        <div className={me.profile.print_patient_copy ? "" : "noprint"}>
          <label className="lang noprint">Patient's copy in <select value={lang} onChange={(e) => setLang(e.target.value)}>{Object.entries(me.languages).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
            {copy && !copy.translated && <small>Advice is shown in English because the translation was not reliable.</small>}</label>
          {copy ? <PatientCopy copy={copy} visit={visit} me={me} /> : <p className="quiet pad noprint">Preparing the patient's copy…</p>}
        </div>
      </div>
    </div>
  );
}

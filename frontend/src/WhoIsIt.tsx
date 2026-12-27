import { Pencil } from "lucide-react";
import { useState } from "react";
import { about, put, walkIn, type Patient, type Spoken } from "./api";

export default function WhoIsIt({ patient, token, filled, spoken, onSaved }: { patient: Patient; token: number; filled: string[]; spoken: Spoken; onSaved: () => void }) {
  const [edit, setEdit] = useState(false);
  const [p, setP] = useState(patient);
  if (!edit) {
    const now = { ...patient, name: walkIn(patient) ? spoken.name ?? patient.name : patient.name, age: patient.age ?? spoken.age ?? null, sex: patient.sex || spoken.sex || "" };
    const fresh = now.name !== patient.name || now.age !== patient.age || now.sex !== patient.sex;
    return (
      <div className="name"><i>{token}</i><div><h1>{now.name}</h1><p>{[about(now), patient.phone].filter(Boolean).join(" · ") || "Age and sex not filled"}{fresh && <small className="from-talk">heard just now; saved when you finish</small>}{filled.length > 0 && <small className="from-talk">{filled.join(", ")} filled from the conversation</small>}</p></div>
        <button className="plain" onClick={() => { setP(patient); setEdit(true); }} aria-label="Edit patient details"><Pencil size={15} /></button></div>
    );
  }
  return (
    <form className="name editing" onSubmit={(e) => { e.preventDefault(); void put(`/v1/patients/${p.id}`, { name: p.name, age: p.age, sex: p.sex, phone: p.phone, no_recording: !!p.no_recording }).then(() => { setEdit(false); onSaved(); }); }}>
      <input aria-label="Name" value={p.name} required maxLength={80} autoFocus onChange={(e) => setP({ ...p, name: e.target.value })} />
      <input aria-label="Age" className="short" inputMode="decimal" placeholder="Age" value={p.age ?? ""} onChange={(e) => setP({ ...p, age: e.target.value === "" ? null : Number(e.target.value.replace(/[^\d.]/g, "")) })} />
      <select aria-label="Sex" value={p.sex} onChange={(e) => setP({ ...p, sex: e.target.value })}><option value="">Sex</option><option value="M">Male</option><option value="F">Female</option><option value="O">Other</option></select>
      <input aria-label="Phone" inputMode="tel" placeholder="Phone" value={p.phone} maxLength={20} onChange={(e) => setP({ ...p, phone: e.target.value })} />
      <label className="tick"><input type="checkbox" checked={!!p.no_recording} onChange={(e) => setP({ ...p, no_recording: e.target.checked })} /> Does not want to be recorded</label>
      <button className="ink">Save</button><button type="button" onClick={() => setEdit(false)}>Cancel</button>
    </form>
  );
}

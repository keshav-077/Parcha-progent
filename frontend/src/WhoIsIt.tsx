import { Pencil } from "lucide-react";
import { useState } from "react";
import { about, put, type Patient } from "./api";

export default function WhoIsIt({ patient, token, onSaved }: { patient: Patient; token: number; onSaved: () => void }) {
  const [edit, setEdit] = useState(false);
  const [p, setP] = useState(patient);
  if (!edit) {
    return (
      <div className="name"><i>{token}</i><div><h1>{patient.name}</h1><p>{[about(patient), patient.phone].filter(Boolean).join(" · ") || "Age and sex not filled"}</p></div>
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

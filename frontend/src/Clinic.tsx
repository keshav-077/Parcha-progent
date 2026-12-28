import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { post, put, type Me, type Profile } from "./api";
import type { Ears } from "./ears";
import Letterhead from "./Letterhead";
import VoiceLesson from "./VoiceLesson";

const FIELDS: [keyof Profile, string, string][] = [
  ["doctor", "Doctor's name", "Dr. …"], ["degree", "Degree", "MBBS, MD (General Medicine)"], ["reg_no", "Medical council registration number", ""],
  ["clinic", "Clinic or hospital", ""], ["address", "Address", ""], ["phone", "Clinic phone", ""], ["hours", "Timings", "Mon to Sat, 10 am to 2 pm"]];

export default function Clinic({ me, ears, busy, onEars, onSaved, onClose, onSwitch }: { me: Me; ears: Ears; busy: boolean; onEars: () => void; onSaved: (m: Me) => void; onClose: () => void; onSwitch: () => void }) {
  const box = useRef<HTMLDialogElement>(null);
  const [p, setP] = useState(me.profile);
  const [mode, setMode] = useState<"" | "claim" | "login">("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [say, setSay] = useState("");
  useEffect(() => { box.current?.showModal(); }, []);
  const run = (fn: () => Promise<void>) => void fn().catch((e) => setSay(e.message));

  return (
    <dialog ref={box} className="clinic" onClose={onClose} aria-labelledby="clinic-title">
      <header><h1 id="clinic-title">Clinic and letterhead</h1><button className="x" onClick={onClose} aria-label="Close"><X size={20} /></button></header>
      <form onSubmit={(e) => { e.preventDefault(); run(async () => { onSaved(await put<Me>("/v1/me", p)); onClose(); }); }}>
        <div className="sheet mini"><Letterhead me={{ ...me, profile: { ...p, doctor: p.doctor || "Dr. Your Name" } }} /></div>
        <div className="grid">{FIELDS.map(([k, l, h]) => <label key={k} className={k === "address" ? "wide" : ""}>{l}<input value={p[k] as string} placeholder={h} maxLength={200} onChange={(e) => setP({ ...p, [k]: e.target.value })} /></label>)}</div>
        <label className="tick"><input type="checkbox" checked={p.capitals} onChange={(e) => setP({ ...p, capitals: e.target.checked })} /> Print medicine names in capitals, generic name first (as the National Medical Commission advises)</label>
        <label className="tick"><input type="checkbox" checked={p.print_patient_copy} onChange={(e) => setP({ ...p, print_patient_copy: e.target.checked })} /> Print the patient's own-language copy too</label>
        <button className="ink">Save letterhead</button>
      </form>
      <VoiceLesson ears={ears} busy={busy} onEars={onEars} />
      <section>
        <h2>Use this clinic on another device</h2>
        {me.email ? <p>Signed in as {me.email}. Use the same email and password there.</p> : (
          <>
            <p>This clinic lives only in this browser. Create a login so you can open it anywhere.</p>
            <div className="row"><button onClick={() => setMode("claim")} aria-pressed={mode === "claim"}>Create a login</button><button onClick={() => setMode("login")} aria-pressed={mode === "login"}>I already have one</button></div>
          </>)}
        {mode && !me.email && (
          <form className="grid" onSubmit={(e) => { e.preventDefault(); run(async () => { const m = await post<Me>(mode === "claim" ? "/v1/account" : "/v1/login", { email, password }); onSaved(m); if (mode === "login") onSwitch(); else { setMode(""); setSay("Login created."); } }); }}>
            <label>Email<input type="email" required value={email} autoComplete="username" onChange={(e) => setEmail(e.target.value)} /></label>
            <label>Password<input type="password" required minLength={mode === "claim" ? 8 : 1} value={password} autoComplete={mode === "claim" ? "new-password" : "current-password"} onChange={(e) => setPassword(e.target.value)} /></label>
            <button className="ink">{mode === "claim" ? "Create login" : "Sign in"}</button>
          </form>)}
        {say && <p role="status" className="note">{say}</p>}
      </section>
      <section className="privacy">
        <h2>Where the words go</h2>
        <p>Recordings and conversations are sent to Google's Gemini and, for the second check, to Groq, to be turned into text and a draft. Recordings are stored encrypted here and deleted after 24 hours. Deleting a visit removes everything at once. The patient's name, age and sex go with it, so that another person's report is not mistaken for theirs. While “Hey Scribe” is on and no visit is running, sound is heard only by this computer; just the few seconds after “Hey Scribe” are sent, to be understood, and they are not kept. If you teach Scribe your voice, the voiceprint stays in this browser and is never sent; the other voices of a visit are compared on this computer only and forgotten with the next patient. This trial is for invented patients only: Google does not allow this service to be used in real clinical practice.</p>
      </section>
    </dialog>
  );
}

import { Check, CircleAlert, FileDown, LoaderCircle, Mic, Pause, Plus, Settings2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { about, get, post, type Known, type Me, type Row, type State, type Visit } from "./api";
import Clinic from "./Clinic";
import NewPatient from "./NewPatient";
import VisitView, { type Handle } from "./VisitView";

const MARK: Record<State, [React.ReactNode, string]> = {
  waiting: [null, "Waiting"], recording: [<Mic size={14} />, "Recording"], paused: [<Pause size={14} />, "Paused"],
  working: [<LoaderCircle size={14} className="spin" />, "Writing"], ready: [<span className="dot" />, "To sign"],
  failed: [<CircleAlert size={14} />, "Needs you"], signed: [<Check size={14} />, "Signed"],
};

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [known, setKnown] = useState<Known[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [clinic, setClinic] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false); // microphone on
  const visit = useRef<Handle>(null);
  const first = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const day = await get<{ visits: Row[] }>("/v1/day");
      setRows(day.visits);
      setError("");
      return day.visits;
    } catch (e) {
      setError((e as Error).message);
      return [];
    }
  }, []);

  const begin = useCallback(async () => {
    try {
      setMe(await post<Me>("/v1/open"));
      setKnown(await get<Known[]>("/v1/medicines"));
      const list = await refresh();
      if (first.current) {
        first.current = false;
        setOpen(list.find((r) => r.state === "recording" || r.state === "paused")?.id ?? null);
      }
    } catch (e) {
      setError((e as Error).message);
    }
  }, [refresh]);

  useEffect(() => { void begin(); }, [begin]);
  useEffect(() => {
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const go = useCallback((id: string | null) => {
    first.current = false; // the doctor has chosen: loading must not override it
    if (id === open) return;
    if (busy && !window.confirm("The microphone is on. Pause this recording and leave?")) return;
    if (busy) visit.current?.pause();
    setOpen(id);
  }, [busy, open]);

  /** After signing or finishing: whoever is waiting, else a blank slip for the next person. */
  const next = useCallback(async () => {
    const list = await refresh();
    const now = list.find((r) => r.id === open);
    setOpen((list.find((r) => r.state === "waiting" && r.token > (now?.token ?? 0)) ?? list.find((r) => r.state === "waiting"))?.id ?? null);
  }, [refresh, open]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.altKey && e.code === "KeyN") { e.preventDefault(); go(null); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [go]);

  if (!me) return <p className="boot">{error || "Opening your clinic…"}</p>;
  const signed = rows.filter((r) => r.state === "signed").length;

  return (
    <div className="desk">
      <aside className="rail noprint">
        <div className="brand"><img src="/icon.svg" alt="" width={34} height={34} /><div><b>Parcha</b><small>{me.profile.clinic || "Your clinic"}</small></div></div>
        <button className="ink" onClick={() => go(null)}><Plus size={18} /> New patient <kbd>Alt N</kbd></button>
        <h2>Today {rows.length > 0 && <span>{signed} of {rows.length} signed</span>}</h2>
        {rows.length > 0 && <ol>
          {rows.map((r) => (
            <li key={r.id}>
              <button className={`token ${r.state}`} aria-current={r.id === open || undefined} onClick={() => go(r.id)}>
                <i>{r.token}</i>
                <span><b>{r.patient.name}</b><small>{about(r.patient)}</small></span>
                <em>{MARK[r.state][0]}{MARK[r.state][1]}</em>
              </button>
            </li>
          ))}
        </ol>}
        {!rows.length && <p className="quiet">Patients you add today appear here.</p>}
        <div className="rail-foot">
          {signed > 0 && <a href="/v1/day.csv" download><FileDown size={16} /> Today's register</a>}
          <button className="plain" onClick={() => setClinic(true)}><Settings2 size={16} /> Clinic and letterhead</button>
        </div>
      </aside>

      <main>
        {error && <p className="note bad noprint" role="alert">{error}</p>}
        {open ? (
          <VisitView key={open} ref={visit} id={open} me={me} known={known} onBusy={setBusy} onChange={refresh} onNext={next}
            onClinic={() => setClinic(true)} onGone={() => { setOpen(null); void refresh(); }} />
        ) : (
          <NewPatient first={!rows.length} onAdded={(v: Visit) => { setOpen(v.id); void refresh(); }} />
        )}
      </main>
      {clinic && <Clinic me={me} onSaved={setMe} onClose={() => setClinic(false)} onSwitch={() => { setClinic(false); setOpen(null); first.current = true; void begin(); }} />}
    </div>
  );
}

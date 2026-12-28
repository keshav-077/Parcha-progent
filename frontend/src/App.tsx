import { Check, CircleAlert, FileDown, LoaderCircle, LogOut, Mic, Pause, PlayCircle, Plus, Settings2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { about, ApiError, get, post, put, walkIn, type Command, type Known, type Me, type Row, type State, type Visit } from "./api";
import { ready, yes } from "./chime";
import Clinic from "./Clinic";
import { Ears, type Do, type EarState } from "./ears";
import NewPatient from "./NewPatient";
import Scribe from "./Scribe";
import SignIn from "./SignIn";
import type { Shared } from "./Signed";
import VisitView, { type Handle } from "./VisitView";

const MARK: Record<State, [React.ReactNode, string]> = {
  waiting: [null, "Waiting"], recording: [<Mic size={14} />, "Recording"], paused: [<Pause size={14} />, "Paused"],
  working: [<LoaderCircle size={14} className="spin" />, "Writing"], ready: [<span className="dot" />, "To sign"],
  failed: [<CircleAlert size={14} />, "Needs you"], signed: [<Check size={14} />, "Signed"],
};

const MANNER = "scribe-voice";
const WANTED = "hands-free"; // the doctor turned "Hey Scribe" on, on this device
const alike = (a: string, b: string) => { const [x, y] = [a, b].map((s) => s.toLowerCase().replace(/[^\p{L}\p{M} ]/gu, "").trim()); return x === y || x.split(" ")[0] === y || y.split(" ")[0] === x; };

type Tour = typeof import("./Guide");

/** Signed out: the sign-in page. Otherwise the app, the first time with the tour on top of it. */
export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [out, setOut] = useState(false);
  const [error, setError] = useState("");
  const [tour, setTour] = useState<Tour | null>(null);
  const [turn, setTurn] = useState(0); // another clinic was opened, or the tour began or ended: start afresh

  const guide = useCallback(async () => {
    try { const t = await import("./Guide"); t.begin(); setTour(t); } catch { /* the app works without it */ }
    setTurn((n) => n + 1);
  }, []);
  const enter = useCallback(async (m: Me) => { if (m.toured) setTurn((n) => n + 1); else await guide(); setMe(m); setOut(false); }, [guide]);
  const look = useCallback(() => {
    setError("");
    get<Me>("/v1/me").then(enter).catch((e) => { if (e instanceof ApiError && e.status === 401) setOut(true); else setError(e.message); });
  }, [enter]);
  useEffect(look, [look]);
  const leave = useCallback(() => { setMe(null); setOut(true); }, []);
  const done = useCallback(() => {
    tour?.end();
    setTour(null);
    setTurn((n) => n + 1);
    void post("/v1/toured").catch(() => undefined);
  }, [tour]);

  if (out) return <SignIn onIn={(m) => void enter(m)} />;
  if (!me) return <div className="boot">{error ? <><p role="alert">{error}</p><button onClick={look}>Try again</button></> : "Opening your clinic…"}</div>;
  return <Desk key={turn} opened={me} tour={tour} onMe={setMe} onTour={() => void guide()} onToured={done} onSwitch={look} onOut={leave} />;
}

function Desk({ opened, tour, onMe, onTour, onToured, onSwitch, onOut }: { opened: Me; tour: Tour | null; onMe: (m: Me) => void; onTour: () => void; onToured: () => void; onSwitch: () => void; onOut: () => void }) {
  const [me, keep] = useState(opened);
  const setMe = useCallback((m: Me) => { keep(m); onMe(m); }, [onMe]);
  const [known, setKnown] = useState<Known[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [clinic, setClinic] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false); // microphone on
  const visit = useRef<Handle>(null);
  const [ear, setEar] = useState<EarState>("off");
  const [note, setNote] = useState("");
  const [asleep, setAsleep] = useState(false); // private: the microphone is off for everything, commands included
  const wanted = useRef(false);
  const begin = useRef<string | null>(null); // this visit starts, or goes on, as soon as it is open
  const end = useRef<string | null>(null); // and this one is finished
  const act = useRef<(d: Do) => Promise<{ ok: boolean; why?: string; recording?: boolean }>>(async () => ({ ok: false }));
  const [heard, setHeard] = useState<Command | null>(null); // what is being said to Scribe, word by word
  const [reply, setReply] = useState(""); // what Scribe says
  const [dead, setDead] = useState(false);
  const level = useRef(0);
  const place = useRef<string>(""); // the open visit, as known to a conversation in progress
  const follow = useRef<string | null>(null); // a finished visit Scribe should still ask about
  const manner = useRef<{ voice: string; language: string }>({ voice: "normal", language: "" });
  const changed = useRef<() => void>(() => undefined);
  const ears = useRef<Ears>(null!);
  ears.current ??= new Ears({
    state: (s) => { setEar(s); if (s === "hearing") setNote(""); }, words: setHeard, said: setReply, note: setNote, dead: setDead,
    level: (v) => { level.current = Math.max(v, level.current * 0.7); },
    proven: () => { setReply(""); visit.current?.hush(ears.current.since()); },
    act: (d) => act.current(d), changed: () => changed.current(), save: async () => { await visit.current?.save(); }, over: (mine) => visit.current?.unhush(mine), spoke: () => visit.current?.spoke(),
    resume: () => { yes(); visit.current?.resume(); },
    desk: () => ({ visit: place.current, recording: ears.current.recording, ...manner.current }),
  });

  const refresh = useCallback(async () => {
    try {
      const day = await get<{ visits: Row[] }>("/v1/day");
      setRows(day.visits);
      setError("");
      return day.visits;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onOut(); else setError((e as Error).message);
      return [];
    }
  }, [onOut]);

  const load = useCallback(async () => {
    try {
      setKnown(await get<Known[]>("/v1/medicines"));
      await refresh(); // always the first page: an unfinished visit is offered there, not opened
    } catch (e) {
      setError((e as Error).message);
    }
  }, [refresh]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const go = useCallback((id: string | null) => {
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

  // ---- "Hey Scribe" -----------------------------------------------------------------------------

  const hearing = useCallback((on: boolean) => {
    wanted.current = on;
    try { if (on) localStorage.setItem(WANTED, "1"); else localStorage.removeItem(WANTED); } catch { /* asked again next time */ }
    setNote("");
    if (on) void ears.current.on(); else ears.current.off();
  }, []);
  useEffect(() => { // on again after a reload, if the browser still allows it
    let asked = false;
    try { asked = localStorage.getItem(WANTED) === "1"; } catch { /* off */ }
    if (asked && !tour) void navigator.permissions?.query({ name: "microphone" as PermissionName }).then((p) => { if (p.state === "granted") hearing(true); }).catch(() => undefined);
    const e = ears.current;
    return () => e.off();
  }, [hearing, tour]);
  async function signOut() {
    if (busy && !window.confirm("The microphone is on. Stop this recording and sign out?")) return;
    if (!me.email && !window.confirm("This clinic has no login, so it cannot be opened again after you sign out. To keep it, press Cancel and create a login under “Clinic and letterhead”.")) return;
    if (busy) visit.current?.pause();
    hearing(false);
    await post("/v1/logout").then(onOut).catch((e) => setError(e.message));
  }
  useEffect(() => { ears.current.recording = busy; }, [busy]);
  useEffect(() => { place.current = open ?? ""; ears.current.who.forget(); }, [open]); // other voices are remembered for one visit only
  const [check, setCheck] = useState(""); // whether Scribe answers only the doctor's voice
  useEffect(() => {
    const who = ears.current.who;
    who.changed = () => setCheck(!who.taught ? "" : who.state);
    who.use(me.id);
  }, [me.id]);
  useEffect(() => { if (ears.current.reviewing && (busy || open !== ears.current.reviewing)) ears.current.leave(); }, [busy, open]); // no questions about the last patient in front of the next
  changed.current = () => { void refresh(); void visit.current?.reload(); void get<Me>("/v1/me").then(setMe).catch(() => undefined); };
  useEffect(() => { try { manner.current = { ...manner.current, ...JSON.parse(localStorage.getItem(MANNER) ?? "{}") }; } catch { /* the usual way */ } }, []);
  /** When a visit ends, Scribe asks for what nobody mentioned and offers to sign, unless the doctor has already moved on. */
  const onFinished = useCallback((id: string) => { if (wanted.current && manner.current.voice !== "off") follow.current = id; }, []);
  useEffect(() => {
    const t = window.setInterval(() => { if (follow.current && follow.current === place.current && !ears.current.recording && ears.current.review(follow.current)) follow.current = null; }, 400);
    return () => window.clearInterval(t);
  }, []);
  const goPrivate = useCallback((on: boolean) => {
    setAsleep(on);
    ears.current.guard(on); // from now on only this computer listens, and only for "Hey Scribe, continue"
    if (on) { setHeard(null); setReply(""); setNote(""); } else if (wanted.current) void ears.current.on();
  }, []);
  useEffect(() => {
    if (ear === "hearing" || ear === "thinking" || ear === "speaking" || (!note && !heard && !reply)) return;
    const t = window.setTimeout(() => { setNote(""); setHeard(null); setReply(""); }, 7000);
    return () => window.clearTimeout(t);
  }, [note, heard, reply, ear]);
  const mic = useCallback(() => ears.current.source(), []);
  const early = useCallback(() => ears.current.after(), []);

  // Everything Scribe may do on this page. Each is what a button does.
  act.current = async (d) => {
    const recording = ears.current.recording, less = ears.current.since(), did = (ok: boolean, why?: string) => ({ ok, why, recording: ears.current.recording });
    try {
      if (d.action === "private") { if (!recording) return did(false, "Nothing is being recorded."); visit.current?.pause(less, true); ears.current.recording = false; return did(true); }
      if (d.action === "finish") { const ok = !!(await visit.current?.finish(less)); if (ok) ears.current.recording = false; return did(ok, ok ? undefined : "The recording could not be finished yet."); }
      if (d.action === "forget") return did(!!(await visit.current?.forget()), "There was nothing to delete.");
      if (d.action === "open") { setOpen(d.visit!); place.current = d.visit!; return did(true); }
      if (d.action === "print") { visit.current?.print(); return did(true); }
      if (d.action === "home") { // the form for a new patient. Nobody is recorded before it is known who they are
        if (recording && !(await visit.current?.finish(less))) return did(false, "The last visit could not be finished yet.");
        ears.current.recording = false; follow.current = null;
        setOpen(null); place.current = ""; void refresh(); return did(true); }
      if (d.action === "register") { const a = document.createElement("a"); a.href = "/v1/day.csv"; a.download = ""; a.click(); return did(true); }
      if (d.action === "tour") { window.setTimeout(onTour, 1500); return did(true); }
      if (d.action === "copy" || d.action === "whatsapp") {
        const ask = new CustomEvent<Shared>("scribe-share", { detail: { language: d.action === "copy" ? d.language : undefined, done: false } });
        window.dispatchEvent(ask);
        return did(ask.detail.done, ask.detail.done ? undefined : d.action === "copy" ? "The signed prescription is not on the screen." : "The message is ready. The browser needs one tap on the WhatsApp button.");
      }
      if (d.action === "voice") {
        manner.current = { voice: d.mode || manner.current.voice, language: d.language || manner.current.language };
        try { localStorage.setItem(MANNER, JSON.stringify(manner.current)); } catch { /* until the page is closed */ }
        return did(true);
      }
      const said = d.patient ?? {};
      if (recording && !(await visit.current?.finish(less))) return did(false, "The last visit could not be finished yet.");
      follow.current = null; // the doctor has moved on: the last slip waits under "To sign"
      const list = await refresh(), here = list.find((r) => r.id === place.current);
      const fits = (r: Row) => r.state === "waiting" && (!said.name || walkIn(r.patient) || alike(r.patient.name, said.name));
      const broken = !recording && d.action === "start" && here && (here.state === "paused" || here.state === "recording") && (!said.name || walkIn(here.patient) || alike(here.patient.name, said.name)); // "continue"
      const pick = broken ? here : !recording && here && fits(here) && (d.action === "start" || !!said.name) ? here
        : said.name ? list.find((r) => r.state === "waiting" && alike(r.patient.name, said.name!)) : d.action === "next" ? list.find((r) => r.state === "waiting" && r.id !== place.current) : undefined;
      let id = pick?.id, who = pick?.patient;
      if (pick) {
        const p = pick.patient, blank = Object.fromEntries(Object.entries(said).filter(([k, v]) => v !== undefined && (k === "name" ? walkIn(p) : (p as unknown as Record<string, unknown>)[k] === null || (p as unknown as Record<string, unknown>)[k] === "")));
        if (Object.keys(blank).length) { who = { ...p, ...blank }; await put(`/v1/patients/${p.id}`, { name: who.name, age: who.age, sex: who.sex, phone: who.phone, no_recording: !!who.no_recording }); }
      } else {
        const v = await post<Visit>("/v1/patients", { name: said.name ?? "Walk-in patient", age: said.age ?? null, sex: said.sex ?? "", phone: said.phone ?? "" });
        id = v.id; who = v.patient;
      }
      const same = id === place.current;
      place.current = id!;
      if (who!.no_recording) { if (!same) setOpen(id!); return did(false, `${who!.name} does not want to be recorded.`); }
      begin.current = id!;
      if (same) { begin.current = null; visit.current?.start(); } else setOpen(id!);
      void refresh();
      for (let i = 0; i < 80 && !ears.current.recording; i++) await new Promise((r) => window.setTimeout(r, 100)); // until the visit has taken over the sound since the command
      if (ears.current.recording) ready();
      return did(ears.current.recording, "The microphone did not start.");
    } catch (e) {
      return did(false, e instanceof ApiError ? e.message : "That did not work.");
    }
  };

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.altKey && e.code === "KeyN" && !tour) { e.preventDefault(); go(null); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [go, tour]);
  const show = useCallback((id: string | null) => { setOpen(id); void refresh(); }, [refresh]);

  const signed = rows.filter((r) => r.state === "signed").length;

  return (
    <>
    <div className={`glow ${asleep ? "off" : ear}`} aria-hidden="true" />
    <div className="desk" inert={!!tour}>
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
          <button className="plain letter" onClick={() => setClinic(true)}><Settings2 size={16} /> Clinic and letterhead</button>
          <button className="plain again" onClick={onTour} disabled={busy}><PlayCircle size={16} /> Take the tour</button>
          <button className="plain" onClick={() => void signOut()}><LogOut size={16} /> Sign out{me.email && <small title={me.email}>{me.email}</small>}</button>
        </div>
      </aside>

      <main>
        <Scribe state={ear} note={note} check={check} onTeach={() => setClinic(true)} recording={busy} asleep={asleep} dead={dead} heard={heard} reply={reply} level={level} onMic={(id) => void ears.current.change(id)} onOn={() => hearing(true)} onOff={() => hearing(false)} onWake={() => ears.current.wake(0, true)} />
        {error && <p className="note bad noprint" role="alert">{error}</p>}
        {open ? (
          <VisitView key={open} ref={visit} id={open} me={me} known={known} onBusy={setBusy} onChange={refresh} onNext={next}
            onFinished={onFinished} guarded={asleep && ear !== "off"} onMicOff={() => hearing(false)} onPrivate={goPrivate} onCalled={() => ears.current.called()} mic={mic} early={early} begin={begin} end={end} staged={open === "tour-recording" ? tour : null} onClinic={() => setClinic(true)} onGone={() => { setOpen(null); void refresh(); }} />
        ) : (<>
          {rows.filter((r) => !tour && (r.state === "recording" || r.state === "paused")).map((r) => (
            <section className="unfinished noprint" key={r.id} aria-label="Unfinished visit">
              <p><b>{r.patient.name}</b>’s visit is not finished. Nothing is being recorded now.</p>
              <button className="ink" onClick={() => { begin.current = r.id; go(r.id); }}><Mic size={18} /> Continue</button>
              <button onClick={() => { end.current = r.id; go(r.id); }}><Check size={18} /> Finish</button>
            </section>
          ))}
          <NewPatient first={!rows.length} spoken={heard?.action === "next" || heard?.action === "start" ? heard.patient : undefined} ears={ear !== "off"} onEars={() => hearing(true)} onAdded={(v: Visit) => { setOpen(v.id); void refresh(); }} />
        </>)}
      </main>
      {clinic && <Clinic me={me} ears={ears.current} busy={busy || asleep} onEars={() => hearing(true)} onSaved={setMe} onClose={() => setClinic(false)} onSwitch={onSwitch} />}
    </div>
    {tour && <tour.default onPlace={show} onDone={onToured} />}
    </>
  );
}

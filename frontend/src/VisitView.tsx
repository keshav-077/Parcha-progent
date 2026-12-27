import { useCallback, useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { about, ApiError, del, get, post, put, type Known, type Me, type Rx, type Visit } from "./api";
import Paper from "./Paper";
import { chime, remind } from "./chime";
import { counted, cut, forget, recover, Recorder, type Grant } from "./recorder";
import Side from "./Side";
import Signed from "./Signed";
import * as spool from "./spool";
import Talk, { type Turn } from "./Talk";
import WhoIsIt from "./WhoIsIt";

export interface Handle { pause: () => void }
interface Props {
  ref: Ref<Handle>; id: string; me: Me; known: Known[]; onBusy: (on: boolean) => void; onChange: () => Promise<unknown>;
  onNext: () => Promise<void>; onClinic: () => void; onGone: () => void;
}
const FAILED: Record<string, string> = {
  NO_AUDIO: "The recording was too short to use.",
  NO_SPEECH: "No speech was heard. Check that the right microphone is selected.",
  SPEECH_BUSY: "The speech service did not answer for two minutes.",
  WRITING_BUSY: "The writing service did not answer for two minutes.",
};

export default function VisitView({ ref, id, me, known, onBusy, onChange, onNext, onClinic, onGone }: Props) {
  const [visit, setVisit] = useState<Visit | null>(null);
  const [rx, setRx] = useState<Rx | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [micOn, setMicOn] = useState(false);
  const [liveOff, setLiveOff] = useState(false);
  const [online, setOnline] = useState(true);
  const [level, setLevel] = useState(0);
  const [seconds, setSeconds] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<number[]>([]);
  const [printing, setPrinting] = useState(false);
  const [silent, setSilent] = useState(false);
  const [unsure, setUnsure] = useState(false);
  const [deaf, setDeaf] = useState(0);
  const [byVoice, setByVoice] = useState(false);
  const recorder = useRef<Recorder | null>(null);
  const before = useRef(0);
  const sample = useRef<{ stop: () => void } | null>(null);
  const version = useRef(0);
  const edits = useRef(0); // local changes not yet confirmed by the server
  const timer = useRef<number | undefined>(undefined);
  const pending = useRef<{ rx: Rx; ok: string[] } | null>(null);
  const saving = useRef<Promise<void>>(Promise.resolve());

  const take = useCallback((v: Visit) => {
    setVisit(v);
    version.current = v.version;
    if (!edits.current) setRx(v.rx);
  }, []);
  const load = useCallback(async () => take(await get<Visit>(`/v1/visits/${id}`)), [id, take]);

  useEffect(() => { load().catch((e) => setError(e.message)); }, [load]);
  const waiting = visit?.state === "working" || !!visit?.checking;
  useEffect(() => {
    if (!waiting) return;
    const t = window.setInterval(() => void get<Visit>(`/v1/visits/${id}`).then((v) => {
      if (!edits.current) take(v);
      if (v.state !== "working") void onChange();
    }).catch(() => undefined), 500);
    return () => window.clearInterval(t);
  }, [waiting, id, take, onChange]);

  useEffect(() => onBusy(micOn), [micOn, onBusy]);
  useEffect(() => {
    if (!micOn) return;
    const t = window.setInterval(() => setSeconds(before.current + (recorder.current?.samples ?? 0) / 16000), 250);
    return () => window.clearInterval(t);
  }, [micOn]);
  // Closing the tab stops the microphone, so ask first. Unsaved typing counts too.
  useEffect(() => {
    const ask = (e: BeforeUnloadEvent) => { if (recorder.current?.capturing || pending.current) e.preventDefault(); };
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, []);
  useEffect(() => () => { recorder.current?.dispose(); sample.current?.stop(); onBusy(false); }, [onBusy]);

  const run = useCallback(async (fn: () => Promise<Visit | void>) => {
    setBusy(true);
    setError("");
    try {
      const v = await fn();
      if (v) take(v);
      return true;
    } catch (e) {
      setError((e as Error).message);
      await load().catch(() => undefined);
      return false;
    } finally {
      setBusy(false);
      void onChange();
    }
  }, [take, load, onChange]);

  // ---- recording ---------------------------------------------------------------------------

  const start = useCallback((source?: MediaStream) => run(async () => {
    // Anything an earlier page left on this device goes first: starting again closes the earlier stretch.
    if (!recorder.current && !(await recover(id))) throw new Error("Part of this visit is still on this device. Check the internet, then press again.");
    const { grant, ...v } = await post<Visit & { grant: Grant }>(`/v1/visits/${id}/start`);
    before.current += (recorder.current?.samples ?? 0) / 16000;
    recorder.current?.dispose();
    setLiveOff(false);
    const r = new Recorder(id, {
      text: (n, text, done) => { setLiveOff(false); setTurns((all) => {
        const key = `${grant.epoch}-${n}`;
        const at = all.findIndex((t) => t.key === key);
        return at < 0 ? [...all, { key, text, done, at: before.current + r.samples / 16000 }] : all.map((t, i) => (i === at ? { ...t, text, done } : t));
      }); },
      spoken: (turn, words) => {
        chime();
        sample.current?.stop();
        setMicOn(false); setByVoice(true); setError("");
        setSeconds(before.current + r.samples / 16000);
        setTurns((all) => all.flatMap((t) => {
          const [epoch, n] = t.key.split("-").map(Number);
          if (epoch !== grant.epoch || n < turn) return [t];
          const text = n === turn ? t.text.split(/\s+/).slice(0, words).join(" ") : "";
          return text ? [{ ...t, text, done: true }] : [];
        }));
        void load().then(onChange);
      },
      unsure: setUnsure,
      liveOff: () => setLiveOff(true),
      deaf: () => setDeaf((n) => n + 1),
      problem: setError,
      online: setOnline,
      level: setLevel,
      stopped: () => { setMicOn(false); void load(); },
      silent: setSilent,
    });
    recorder.current = r;
    try {
      setSilent(false);
      await r.start(grant, source);
      setMicOn(true);
      setByVoice(false);
      return v as Visit;
    } catch (e) {
      r.stopMic();
      await post(`/v1/visits/${id}/pause`, { epoch: grant.epoch, cutoff_sample: 0 });
      const denied = (e as Error).name === "NotAllowedError";
      throw new Error(denied ? "The browser is blocking the microphone. Click the lock icon beside the address, allow the microphone, then press resume."
        : "No microphone was found. Connect one and press resume, or use a recording instead.");
    }
  }), [id, run, load, onChange]);

  const pause = useCallback(() => {
    const r = recorder.current;
    if (!r?.capturing || !r.grant) return;
    r.stopMic(); // the microphone is off before anything is sent
    const cutoff = r.settle(), epoch = r.grant.epoch;
    chime();
    sample.current?.stop();
    setMicOn(false);
    setVisit((v) => (v ? { ...v, state: "paused" } : v));
    void cut(id, epoch, cutoff);
    const tell = () => void post<Visit>(`/v1/visits/${id}/pause`, { epoch, cutoff_sample: cutoff }).then(take).then(onChange).catch((e) => {
      if (e instanceof ApiError && e.status === 0) window.setTimeout(tell, 2000);
    });
    tell();
  }, [id, take, onChange]);
  useImperativeHandle(ref, () => ({ pause }), [pause]);

  // No answer means private: a missed sentence can be said again, a private one cannot be unsaid.
  useEffect(() => {
    if (!unsure) return;
    chime();
    const t = window.setTimeout(() => { setByVoice(true); pause(); }, 12000);
    return () => window.clearTimeout(t);
  }, [unsure, pause]);
  useEffect(() => { // the warning stays for a minute after the last sentence nobody could check
    if (!deaf) return;
    const t = window.setTimeout(() => setDeaf(0), 60000);
    return () => window.clearTimeout(t);
  }, [deaf]);
  useEffect(() => (visit?.state === "paused" && !micOn ? remind(120) : undefined), [visit?.state, micOn]);

  const forgetLast = useCallback(async (seconds: number): Promise<number> => {
    let gone = 0;
    await run(async () => {
      const v = await post<Visit & { cuts: Record<string, number>; forgotten: number }>(`/v1/visits/${id}/forget`, { seconds });
      for (const [epoch, at] of Object.entries(v.cuts)) await cut(id, Number(epoch), at);
      gone = v.forgotten;
      return v;
    });
    if (gone) {
      const left = Math.max(0, before.current + (recorder.current?.samples ?? 0) / 16000 - gone);
      recorder.current?.dispose();
      recorder.current = null;
      before.current = left;
      setSeconds(left);
      setTurns((all) => all.filter((t) => t.at <= left));
    }
    return gone;
  }, [id, run]);

  const finish = useCallback(async (thenNext: boolean) => {
    const r = recorder.current;
    const live = r?.capturing && r.grant;
    r?.stopMic();
    const total = live ? r.settle() : null;
    if (live) await cut(id, live.epoch, total!); // an open question about privacy counts as yes
    sample.current?.stop();
    setMicOn(false);
    const ok = await run(async () => {
      if (!(r ? await r.flush() : await recover(id))) throw new Error("Part of the recording has not reached the server yet. Check the internet and press Finish again.");
      const v = await post<Visit>(`/v1/visits/${id}/finish`, { final_sample: total, captured: counted(id) });
      await spool.purge(id);
      forget(id);
      r?.dispose();
      return v;
    });
    if (ok && thenNext) await onNext();
  }, [id, run, onNext]);

  async function playSample(name: string) {
    const context = new AudioContext();
    const buffer = await fetch(`/samples/${name}.mp3`).then((r) => r.arrayBuffer()).then((b) => context.decodeAudioData(b));
    const source = context.createBufferSource();
    const out = context.createMediaStreamDestination();
    source.buffer = buffer;
    source.connect(out);
    source.connect(context.destination);
    sample.current = { stop: () => { source.onended = null; try { source.stop(); } catch { /* not started */ } void context.close().catch(() => undefined); sample.current = null; } };
    source.onended = () => window.setTimeout(() => void finish(false), 700);
    if (await start(out.stream)) source.start();
  }

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (!e.altKey || !recorder.current?.capturing) return;
      if (e.code === "KeyP") { e.preventDefault(); pause(); }
      if (e.code === "KeyF") { e.preventDefault(); void finish(false); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [pause, finish]);

  // ---- editing: saved by itself, one request at a time ----------------------------------------

  const flush = useCallback((): Promise<void> => {
    window.clearTimeout(timer.current);
    saving.current = saving.current.then(async () => {
      const work = pending.current;
      if (!work) return;
      pending.current = null;
      const at = edits.current;
      try {
        const v = await put<Visit>(`/v1/visits/${id}/rx`, { version: version.current, ...work });
        version.current = v.version;
        if (edits.current === at) edits.current = 0;
        setVisit(v);
        setError("");
      } catch (e) {
        setError((e as Error).message);
        if (e instanceof ApiError && e.status === 0) {
          pending.current ??= work; // offline: keep it and try again
          timer.current = window.setTimeout(() => void flush(), 3000);
        } else {
          edits.current = 0;
          await load().catch(() => undefined);
        }
      }
    });
    return saving.current;
  }, [id, load]);

  const change = useCallback((next: Rx, ok?: string[]) => {
    edits.current += 1;
    setRx(next);
    setVisit((v) => (v && ok ? { ...v, ok } : v));
    pending.current = { rx: next, ok: ok ?? pending.current?.ok ?? visit?.ok ?? [] };
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void flush(), ok ? 0 : 450);
  }, [flush, visit?.ok]);

  async function sign(print: boolean) {
    await flush();
    const ok = await run(() => post<Visit>(`/v1/visits/${id}/sign`, { version: version.current }));
    if (ok && print) setPrinting(true);
  }

  if (!visit) return <p className="quiet pad">{error || "Opening…"}</p>;
  const open = visit.checks.filter((c) => c.level === "must" && (!visit.ok.includes(c.id) || !c.can_confirm));

  return (
    <div className="visit">
      <header className="who noprint">
        <WhoIsIt patient={visit.patient} token={visit.token} onSaved={() => { void load(); void onChange(); }} />
        {!micOn && visit.state !== "signed" && (
          <button className="plain" onClick={() => {
            if (window.confirm(`Delete this visit for ${visit.patient.name}? The recording and prescription will be gone.`)) void del(`/v1/visits/${id}`).then(async () => { await spool.purge(id); onGone(); }).catch((e) => setError(e.message));
          }}>Delete visit</button>
        )}
      </header>
      {error && <p className="note bad noprint" role="alert">{error}</p>}

      {["waiting", "recording", "paused"].includes(visit.state) && (
        <Talk visit={visit} micOn={micOn} turns={turns} liveOff={liveOff} deaf={deaf > 0} online={online} seconds={seconds} level={level} silent={silent} busy={busy} unsure={unsure} byVoice={byVoice}
          onAnswer={(yes) => { if (yes) pause(); else recorder.current?.goOn(); }} onForget={forgetLast}
          onAgreed={() => void put(`/v1/patients/${visit.patient.id}`, { ...visit.patient, no_recording: false }).then(load).catch((e) => setError(e.message))}
          onStart={() => void start()} onPause={pause} onFinish={(n) => void finish(n)}
          onUpload={(f) => { const form = new FormData(); form.append("file", f); void run(() => post<Visit>(`/v1/visits/${id}/upload`, form)); }}
          onText={(text) => void run(() => post<Visit>(`/v1/visits/${id}/text`, { text }))}
          onHand={() => void run(() => post<Visit>(`/v1/visits/${id}/by-hand`))}
          onSample={(n) => void playSample(n).catch(() => setError("The sample could not be played."))} />
      )}

      {visit.state === "working" && (
        <section className="writing" role="status">
          <div className="sheet ghost" aria-hidden="true"><i /><i /><i /><i /><i /></div>
          <h2>{visit.step === "busy" ? "The service is busy. Still trying" : visit.step === "writing" ? "Writing the prescription" : "Going through what was said"}</h2>
          <p>{visit.patient.name}, {about(visit.patient) || "no age given"}. You can call the next patient; this will wait under “To sign”.</p>
          <button className="ink" onClick={() => void onNext()}>Call the next patient</button>
        </section>
      )}

      {visit.state === "failed" && (
        <section className="writing">
          <h2>{FAILED[visit.error ?? ""] ?? "The prescription could not be written."}</h2>
          <p>The recording is safe. Nothing has been signed or printed.</p>
          <div className="row"><button className="ink" disabled={busy} onClick={() => void run(() => post<Visit>(`/v1/visits/${id}/retry`))}>Try again</button>
            <button disabled={busy} onClick={() => void run(() => post<Visit>(`/v1/visits/${id}/by-hand`))}>Write it myself</button></div>
        </section>
      )}

      {visit.state === "ready" && rx && (
        <>
          <div className="work">
            <Paper rx={rx} visit={visit} me={me} known={known} open={visit.checks.filter((c) => !visit.ok.includes(c.id))} onChange={change} onPick={setPicked} onClinic={onClinic}
              onRepeat={() => void flush().then(() => run(() => post<Visit>(`/v1/visits/${id}/repeat-last`)))} />
            <Side visit={visit} rx={rx} known={known} picked={picked} onPick={setPicked} onChange={change}
              onSplit={async (use) => { await flush(); await run(() => post<Visit>(`/v1/visits/${id}/split`, { use })); }}
              onSay={async (body) => { await flush(); const v = await post<Visit & { heard: string; changed: number; question: string }>(`/v1/visits/${id}/${body instanceof FormData ? "say-audio" : "say"}`, body); edits.current = 0; take(v); return v; }} />
          </div>
          <footer className="signbar noprint">
            <span role="status">{open.length ? `${open.length} thing${open.length > 1 ? "s" : ""} need${open.length > 1 ? "" : "s"} you before signing` : visit.checking ? "Second check is still running" : "Ready to sign"}</span>
            <button disabled={busy || open.length > 0} onClick={() => void sign(false)}>Sign</button>
            <button className="ink big" disabled={busy || open.length > 0} onClick={() => void sign(true)}>Sign and print</button>
          </footer>
        </>
      )}

      {visit.state === "signed" && visit.rx && (
        <Signed visit={visit} me={me} printNow={printing} onPrinted={() => setPrinting(false)} onNext={() => void onNext()} onClinic={onClinic}
          onEdit={() => void run(() => post<Visit>(`/v1/visits/${id}/reopen`))} />
      )}
    </div>
  );
}

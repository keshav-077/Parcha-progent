import { Eraser, FileAudio, Keyboard, Mic, MicOff, PenLine, Play, Square } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { clock, niceDate, type Visit } from "./api";

export interface Turn { key: string; text: string; done: boolean; at: number; english?: string }
interface Props {
  visit: Visit; micOn: boolean; turns: Turn[]; liveOff: boolean; deaf: boolean; online: boolean; seconds: number; level: number; silent: boolean; busy: boolean;
  onStart: () => void; onPause: () => void; onFinish: (next: boolean) => void; onUpload: (f: File) => void; onText: (t: string) => void;
  /** Somebody asked for privacy. Otherwise the recording was only interrupted. */
  secret: boolean;
  /** "Next patient, please" was heard. */
  another: boolean; onAnother: (yes: boolean) => void;
  unsure: boolean; byVoice: boolean; onAnswer: (yes: boolean) => void; onForget: (seconds: number) => Promise<number>; onAgreed: () => void;
  guarded: boolean; onMicOff: () => void; onHand: () => void; onSample: (name: string) => void; ahead: React.ReactNode;
}
const SAMPLES = [["te-fever", "Telugu"], ["hi-allergy-trap", "Hindi"], ["ta-gastric", "Tamil"], ["en-knee", "English"]];

export default function Talk(p: Props) {
  const { visit, micOn } = p;
  const [typing, setTyping] = useState(false);
  const [text, setText] = useState("");
  const file = useRef<HTMLInputElement>(null);
  const feed = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  const [forgot, setForgot] = useState(0);
  useEffect(() => { if (micOn) setForgot(0); }, [micOn]);
  useEffect(() => { if (follow && feed.current) feed.current.scrollTop = feed.current.scrollHeight; }, [p.turns, follow]);

  if (visit.state === "waiting" && visit.patient.no_recording) {
    return (
      <section className="ready-room">
        <span className="mic never"><MicOff size={44} /><b>Not recorded</b></span>
        <p>{visit.patient.name} does not want to be recorded, so this visit is not recorded.</p>
        <button className="ink big" onClick={p.onHand} disabled={p.busy}><PenLine size={18} /> Write it myself</button>
        <button className="plain" onClick={p.onAgreed} disabled={p.busy}>They have agreed now</button>
      </section>
    );
  }

  if (visit.state === "waiting") {
    return (
      <section className="ready-room">
        <button className="mic" disabled={p.busy} onClick={p.onStart} autoFocus aria-describedby="agree"><Mic size={44} /><b>Start listening</b></button>
        <p id="agree">Pressing this records that everyone in the room agrees. Put the laptop or phone on the desk and talk as usual.</p>
        {visit.last && (
          <div className="last">
            <h2>Last visit, {niceDate(visit.last.date)}</h2>
            <p>{visit.last.rx.diagnosis.map((d) => d.text).join(", ") || "No diagnosis recorded"}</p>
            <ul>{visit.last.rx.medicines.filter((m) => m.action !== "stop").map((m) => <li key={m.id}>{[m.name, m.strength, m.pattern || m.frequency, m.duration].filter(Boolean).join(" ")}</li>)}</ul>
            {visit.last.rx.allergies.length > 0 && <p className="allergy">Allergic to {visit.last.rx.allergies.map((a) => a.text).join(", ")}</p>}
          </div>
        )}
        <div className="other-ways">
          <button onClick={() => file.current?.click()} disabled={p.busy}><FileAudio size={18} /> Use a recording</button>
          <button onClick={() => setTyping(!typing)} disabled={p.busy} aria-expanded={typing}><Keyboard size={18} /> Paste a conversation</button>
          <button onClick={p.onHand} disabled={p.busy}><PenLine size={18} /> Write it myself</button>
          <input ref={file} type="file" hidden accept="audio/*,video/webm,video/mp4" onChange={(e) => { const f = e.target.files?.[0]; if (f) p.onUpload(f); e.target.value = ""; }} />
        </div>
        {typing && (
          <div className="paste">
            <textarea rows={9} value={text} onChange={(e) => setText(e.target.value)} aria-label="Conversation" autoFocus
              placeholder={"One line for each person who speaks.\nDoctor: …\nPatient: …"} />
            <button className="ink" disabled={p.busy || text.trim().length < 3} onClick={() => p.onText(text)}>Write the prescription</button>
          </div>
        )}
        <p className="samples">Nobody around? Hear a made-up consultation in {SAMPLES.map(([f, l], i) => (
          <span key={f}>{i > 0 && (i === SAMPLES.length - 1 ? " or " : ", ")}<button className="link" disabled={p.busy} onClick={() => p.onSample(f)}>{l}</button></span>))}.</p>
      </section>
    );
  }

  if (!micOn) {
    return (
      <section className="private">
        <div role="status">
          <MicOff size={54} aria-hidden="true" />
          <h2>{p.secret ? "Private" : "Not recording"}</h2>
          <p>{!p.secret ? "This visit was interrupted, not ended. Nothing said now is part of it. Say “Hey Scribe, continue”, or press Continue." : p.guarded ? "Nothing said now is saved or sent. Only this computer is listening, and only for “Hey Scribe, continue”." : "The microphone is off. Nothing said now is heard, saved or sent."}</p>
          {p.secret && p.byVoice && <p className="why">Turned off because someone asked for privacy. Not what you wanted? Press “Continue”.</p>}
        </div>
        <button className="again" onClick={p.onStart} disabled={p.busy} autoFocus><Play size={22} /> Continue</button>
        {p.guarded && <button onClick={p.onMicOff}><MicOff size={18} /> Turn the microphone fully off</button>}
        {(p.seconds > 0 || forgot > 0) && <div className="forget">
          <button onClick={() => void p.onForget(60).then((gone) => setForgot((n) => n + gone))} disabled={p.busy || p.seconds <= 0}><Eraser size={18} /> {forgot ? "Forget one more minute" : "Also forget the last minute"}</button>
          <p role="status">{forgot ? `The last ${clock(forgot)} of the recording is deleted.` : "For when the private part was said before you turned it off."}</p>
        </div>}
        <div className="row"><span>{clock(p.seconds)} recorded</span>
          <button onClick={() => p.onFinish(true)} disabled={p.busy}>Finish, call next</button>
          <button onClick={() => p.onFinish(false)} disabled={p.busy}><Square size={15} fill="currentColor" /> Finish</button></div>
      </section>
    );
  }

  return (
    <div className="with-ahead">
    <section className="listening on">
      <div className="feed" ref={feed} role="log" aria-live="off" aria-label="What is being said" tabIndex={0}
        onScroll={(e) => { const el = e.currentTarget; setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 40); }}>
        {!p.turns.length && <p className="quiet">{p.liveOff ? "Live words are not available right now. Everything is still being recorded." : "Listening. Words appear here as you speak."}</p>}
        {p.turns.map((t) => <p key={t.key} className={t.done ? "" : "now"}>{t.text}{t.english && <small>{t.english}</small>}</p>)}
        {p.liveOff && p.turns.length > 0 && <p className="quiet">Live words stopped, but everything is still being recorded.</p>}
      </div>
      {p.unsure && <div className="ask" role="alertdialog" aria-label="Go private?">
        <p><b>Go private?</b> It sounded like someone may not want this recorded. Nothing is being sent while you decide. No answer means yes.</p>
        <button className="ink" onClick={() => p.onAnswer(true)} autoFocus>Go private</button><button onClick={() => p.onAnswer(false)}>No, keep listening</button></div>}
      {p.another && <div className="ask" role="alertdialog" aria-label="Next patient?">
        <p><b>Next patient?</b> {visit.patient.name}’s visit is still open. What is said now stays on this device until you answer. No answer stops the recording.</p>
        <button className="ink" onClick={() => p.onAnother(true)} autoFocus>Finish, call next</button><button onClick={() => p.onAnother(false)}>No, same patient</button></div>}
      {p.silent && micOn && <p className="note" role="alert">I cannot hear anything. Check that the microphone is not muted and that the right one is selected in the browser.</p>}
      {!p.online && micOn && <p className="note">No internet. The recording is being kept safely on this device and will be sent when it returns.</p>}
      <div className="bar">
        <div className="meter" role="status">
          <span className="pulse" style={{ transform: `scale(${1 + Math.min(1, p.level * 7)})` }} aria-hidden="true" />
          <b>{clock(p.seconds)}</b> <span>{p.unsure || p.another ? "Waiting for you" : "Listening"}</span>
        </div>
        <button className="hush" onClick={p.onPause}><MicOff size={18} /> Private <kbd>Alt P</kbd></button>
        <button onClick={() => p.onFinish(true)} disabled={p.busy}>Finish, call next</button>
        <button className="ink big" onClick={() => p.onFinish(false)} disabled={p.busy}><Square size={16} fill="currentColor" /> Finish <kbd>Alt F</kbd></button>
      </div>
      <p className={p.deaf ? "tip warn" : "tip"} role={p.deaf ? "alert" : undefined}>{p.deaf ? "The voice service is busy, so a spoken request for privacy may be missed. Use the Private button." : p.liveOff ? "Voice commands may be slow right now. For private talk, use the Private button." : "For private talk, press Private or say “Hey Scribe, go private”. Patients can just say they do not want this recorded."}</p>
    </section>
    {p.ahead}
    </div>
  );
}

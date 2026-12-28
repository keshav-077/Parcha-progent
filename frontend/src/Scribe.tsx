import { ChevronDown, LoaderCircle, MicOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Command } from "./api";
import { mics, type EarState } from "./ears";

interface Props {
  state: EarState; note: string; recording: boolean; asleep: boolean; dead: boolean; heard: Command | null; reply: string; level: { current: number };
  /** "" : not taught, anybody can call. Otherwise the state of the voice check. */
  check: string; onTeach: () => void;
  onOn: () => void; onOff: () => void; onWake: () => void; onMic: (id: string) => void;
}
const DID: Record<Command["action"], string> = { next: "Next patient", start: "Start", finish: "Finish", private: "Go private", none: "" };

/** Top right on every screen. The bars move with the room's sound, and what is said after "Hey Scribe" appears underneath as it is spoken. */
export default function Scribe({ state, note, recording, asleep, dead, heard, reply, level, check, onTeach, onOn, onOff, onWake, onMic }: Props) {
  const orb = useRef<HTMLSpanElement>(null);
  const [list, setList] = useState<MediaDeviceInfo[]>([]);
  const [now, setNow] = useState("");
  const [open, setOpen] = useState(false);
  const live = state === "ready" || state === "hearing" || state === "thinking";
  useEffect(() => {
    if (!live) return;
    let frame = 0;
    const move = () => {
      orb.current?.querySelectorAll("i").forEach((bar, i) => { (bar as HTMLElement).style.height = `${5 + Math.min(20, level.current * (i === 1 || i === 2 ? 26 : 16))}px`; });
      frame = requestAnimationFrame(move);
    };
    move();
    return () => cancelAnimationFrame(frame);
  }, [live, level]);
  useEffect(() => {
    if (state !== "ready") return;
    void mics().then((d) => { setList(d); let id = ""; try { id = localStorage.getItem("microphone") ?? ""; } catch { /* usual one */ } setNow(d.some((x) => x.deviceId === id) ? id : d[0]?.deviceId ?? ""); }).catch(() => undefined);
  }, [state]);

  const words = { off: asleep ? "Not listening" : "Turn on “Hey Scribe”", loading: "Getting ready…", ready: asleep ? "“Hey Scribe, continue”" : "Say “Hey Scribe”", hearing: reply ? "Your answer?" : "Yes, doctor?", thinking: "One moment…", speaking: "Scribe" }[state];
  const under = {
    off: asleep ? "Private" : "Work without touching the laptop", loading: "Allow the microphone", ready: asleep ? "Private. Heard only by this computer" : recording ? "ask anything: finish, next patient, private" : "ask me anything about the app",
    hearing: /sign it/i.test(reply) ? "Say “yes” or “sign it”" : reply ? "No need to say “Hey Scribe”" : "Speak now", thinking: "Working on it", speaking: "Say “Hey Scribe” to interrupt",
  }[state];
  const p = heard?.patient ?? {};
  const facts: [string, string | undefined][] = [["Name", p.name], ["Age", p.age === undefined || p.age === null ? undefined : p.age < 1 ? `${Math.round(p.age * 12)} months` : `${p.age}`], ["Sex", p.sex && { M: "Male", F: "Female", O: "Other" }[p.sex]], ["Phone", p.phone]];
  const taking = state === "hearing" || state === "thinking" || state === "speaking";
  return (
    <div className={`scribe ${state} noprint`}>
      <div className="call">
        <button onClick={state === "off" ? onOn : onWake} disabled={asleep || !["off", "ready", "speaking"].includes(state)}>
          <span className="orb" ref={orb} aria-hidden="true">{state === "loading" || state === "thinking" ? <LoaderCircle size={20} className="spin" /> : state === "off" ? <MicOff size={18} /> : <><i /><i /><i /><i /></>}</span>
          <span><b>{words}</b><small>{under}</small></span>
        </button>
        {state === "ready" && <button className="x" onClick={() => setOpen(!open)} aria-expanded={open} aria-label="Microphone settings"><ChevronDown size={18} /></button>}
      </div>
      {asleep && note && <div className="heard" role="status" aria-live="polite"><p>{note}</p></div>}
      {!asleep && (taking || heard || reply || note || dead || (open && state === "ready")) && (
        <div className="heard" role="status" aria-live="polite">
          {dead && live && <p className="bad"><b>No sound is coming from this microphone.</b> It may be muted. Unmute it, or choose another one.</p>}
          {reply && <p className="reply"><b>Scribe</b> {reply}</p>}
          {(taking || heard) && <p className="said">{heard?.heard || (state === "hearing" ? "Listening… your words appear here" : state === "thinking" ? "…" : "")}</p>}
          {heard && (heard.action === "next" || heard.action === "start") && <dl>{facts.map(([k, v]) => <div key={k} className={v ? "in" : ""}><dt>{k}</dt><dd>{v ?? "–"}</dd></div>)}</dl>}
          {heard && heard.action !== "none" && taking && <p className="does">{DID[heard.action]}</p>}
          {note && <p>{note}</p>}
          {state === "ready" && (open || dead) && <>
            <label>Microphone <select value={now} onChange={(e) => { setNow(e.target.value); onMic(e.target.value); }}>{list.map((d, i) => <option key={d.deviceId} value={d.deviceId}>{d.label || `Microphone ${i + 1}`}</option>)}</select></label>
            <p><small>The bars on the badge should move when you speak. Until you say “Hey Scribe”, only this computer hears you.</small></p>
            <p><small>{check === "ready" ? "Answers only your voice." : check === "loading" ? "Getting your voice ready. Until then it answers everybody." : check ? "The voice check could not be loaded, so it answers everybody." : "It answers everybody in the room."}</small> <button className="link" onClick={onTeach}>{check ? "Your voice" : "Teach it your voice"}</button></p>
            <button className="plain" onClick={onOff}><MicOff size={15} /> Turn the microphone off</button></>}
        </div>
      )}
    </div>
  );
}

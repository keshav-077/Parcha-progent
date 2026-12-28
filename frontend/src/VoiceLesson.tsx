import { Check, Mic, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { Ears } from "./ears";
import { average, join, like, type Print } from "./voiceId";

const TIMES = 6, READ_S = 9; // seconds of speech, without the pauses
const MINE = "Good morning, please sit down. Tell me what happened, since when, and whether you have taken any medicine for it. I will examine you now, and then we will decide together what to do.";
const THEIRS = "Doctor, I have had this pain since yesterday morning. I could not sleep well at night, and I took one tablet. It is a little better now, but I still feel weak and I do not want to eat.";
type Step = "" | "wait" | "names" | "read" | "try" | "theirs" | "tryThem";

/** The doctor says "Hey Scribe" a few times and reads one passage. Then anybody can try whether Scribe tells them apart. */
export default function VoiceLesson({ ears, busy, onEars }: { ears: Ears; busy: boolean; onEars: () => void }) {
  const who = ears.who;
  const [step, setStep] = useState<Step>("");
  const [count, setCount] = useState(0);
  const [part, setPart] = useState(0); // of the reading, 0 to 1
  const [say, setSay] = useState("");
  const [taught, setTaught] = useState(who.taught);
  const [tries, setTries] = useState({ me: [0, 0], them: [0, 0] }); // answered, said
  const now = useRef<Step>("");
  const names = useRef<Print[]>([]), read = useRef<Print[]>([]), odd = useRef(0);
  const speech = useRef<{ frames: Int16Array[]; loud: number; quiet: number }>({ frames: [], loud: 0, quiet: 0 });
  const to = (s: Step) => { now.current = s; speech.current = { frames: [], loud: 0, quiet: 0 }; setPart(0); setStep(s); };
  useEffect(() => () => { ears.lesson = null; who.forget(); }, [ears, who]);

  async function name(sound: Int16Array) {
    const at = now.current, v = at === "names" || at === "try" || at === "tryThem" ? await who.print(sound) : null;
    if (!v || now.current !== at) return;
    if (at !== "names") {
      const ok = who.isDoctor(v), k = at === "try" ? "me" : "them";
      setSay(ok ? "Scribe would answer." : "Not recognised: Scribe would not answer.");
      return setTries((t) => ({ ...t, [k]: [t[k][0] + +ok, t[k][1] + 1] }));
    }
    if (names.current.length && like(v, average(names.current)) < 0.45) { // a cough, somebody else, or a first try that went wrong
      if (++odd.current >= 3) { names.current = []; odd.current = 0; setCount(0); return setSay("These did not sound alike. Let us start again: say it the way you normally do."); }
      return setSay("That one sounded different. Once more, please.");
    }
    names.current.push(v);
    setCount(names.current.length);
    setSay("");
    if (names.current.length === TIMES) { read.current = []; to("read"); }
  }
  /** Reading aloud: pieces of up to four seconds. */
  function frame(pcm: Int16Array, loud: boolean) {
    if (now.current !== "read" && now.current !== "theirs") return;
    const s = speech.current;
    if (loud || s.frames.length) s.frames.push(pcm);
    if (loud) { s.loud++; s.quiet = 0; } else s.quiet++;
    if (s.frames.length < 40 && s.quiet < 4) return;
    const enough = s.loud >= 10, sound = join(s.frames), at = now.current, seconds = s.loud / 10;
    speech.current = { frames: [], loud: 0, quiet: 0 };
    if (!enough) return;
    void (async () => {
      if (at === "theirs") await who.learn(sound);
      const v = at === "read" ? await who.print(sound) : null;
      if (now.current !== at) return;
      if (v) read.current.push(v);
      setPart((p) => {
        const next = p + seconds / (at === "theirs" ? READ_S + 1 : READ_S);
        if (next >= 1) window.setTimeout(() => done(at), 0);
        return Math.min(1, next);
      });
    })();
  }
  function done(at: Step) {
    if (now.current !== at) return;
    if (at === "theirs") { setSay(""); return to("tryThem"); }
    who.keep(names.current, read.current);
    ears.lesson = null;
    setTaught(true);
    setSay("Done. From now on Scribe answers only your voice on this computer.");
    to("");
  }
  async function begin(first: Step) {
    setSay("");
    if (busy) return setSay("Finish the visit first.");
    to("wait");
    onEars();
    const loaded = await who.load();
    for (let i = 0; i < 100 && ears.state !== "ready"; i++) await new Promise((r) => window.setTimeout(r, 200));
    if (now.current !== "wait") return;
    if (!loaded || ears.state !== "ready") { to(""); return setSay(loaded ? "The microphone is not on. Allow it, then try again." : "This browser could not load the voice check."); }
    names.current = []; odd.current = 0; setCount(0);
    if (first === "try") { who.forget(); setTries({ me: [0, 0], them: [0, 0] }); }
    ears.lesson = { name: (x) => void name(x), frame };
    to(first);
  }
  const stop = () => { ears.lesson = null; who.forget(); setSay(""); to(""); };
  const score = ([ok, all]: number[]) => <b>{ok} of {all}</b>;

  return (
    <section className="lesson" aria-labelledby="lesson-title">
      <h2 id="lesson-title">Answer only my voice</h2>
      {step === "" && !taught && <>
        <p>Now anybody in the room can say “Hey Scribe”. Teach it your voice, and it answers only you. It takes about a minute, in the room and with the microphone you use for patients.</p>
        <button className="ink" onClick={() => void begin("names")}><Mic size={18} /> Teach Scribe my voice</button></>}
      {step === "" && taught && <>
        <p><Check size={18} /> Scribe answers only your voice on this computer. Tapping the badge always works, and anybody can still ask not to be recorded.</p>
        <div className="row"><button onClick={() => void begin("try")}>Try it</button><button onClick={() => void begin("names")}>Teach again</button>
          <button className="plain" onClick={() => { who.remove(); setTaught(false); setSay("Deleted. Scribe answers everybody again."); }}><Trash2 size={16} /> Delete my voice</button></div></>}
      {step === "wait" && <p>Getting ready…</p>}
      {step === "names" && <>
        <p className="ask-for">Say <b>“Hey Scribe”</b>, then wait a moment. {count} of {TIMES}</p>
        <div className="dots" aria-hidden="true">{Array.from({ length: TIMES }, (_, i) => <i key={i} className={i < count ? "in" : ""} />)}</div></>}
      {(step === "read" || step === "theirs") && <>
        <p>{step === "read" ? "Now read this aloud, the way you talk to a patient. Or say anything else, in any language." : "The other person reads this aloud, as a patient would. Or says anything else, in any language."}</p>
        <blockquote>{step === "read" ? MINE : THEIRS}</blockquote>
        <progress value={part} max={1} aria-label="How much has been heard" /></>}
      {(step === "try" || step === "tryThem") && <>
        <p className="ask-for">{step === "try" ? "You:" : "The other person:"} say <b>“Hey Scribe”</b> as often as you like.</p>
        <p>You were recognised {score(tries.me)} times. {tries.them[1] > 0 && <>The other person got in {score(tries.them)} times.</>}</p>
        <div className="row">{step === "try" ? <button onClick={() => { setSay(""); to("theirs"); }}>Now somebody else</button> : <button onClick={() => { setSay(""); to("try"); }}>Me again</button>}</div></>}
      {!["", "wait"].includes(step) && <button className="plain" onClick={stop}>Stop</button>}
      {say && <p role="status" className="note">{say}</p>}
    </section>
  );
}

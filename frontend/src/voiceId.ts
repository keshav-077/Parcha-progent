// Whose "Hey Scribe" was it? The doctor teaches the phrase once. During a visit the other voices in the room are learned from ordinary talk,
// because "the doctor or this patient?" is a far easier question than "the doctor or anybody?".
// Everything here stays on this computer. The doctor's voiceprint is kept in this browser; the others only in memory, until the next patient.
// Measured before it was built: see memory.md, section 18.

type Print = Float32Array;
interface Saved { phrase: number[]; talk: number[] }
/** Pieces of talk that sound like one person. One of them is usually the doctor. */
interface Group { sum: Print; s: number; n: number }

const APART = 0.22; // so much closer to the doctor than to a voice that is certainly somebody else's
const LEAST = 0.4; // and at least this close to the doctor
const ALONE = 0.5; // nobody else has talked enough to be compared with
const TO_SIGN = 0.6; // the same, when a signature waits: that cannot be undone
const SURELY = 0.05; // "yes" and "sign it" are short: they are taken for the patient's only if they are this much closer to the patient
const PERHAPS = 0.15; // and this much, if that voice could also be the doctor's own ordinary talk
const KNOWN_S = 9; // seconds of talk, in at least three pieces, before another voice is known well enough
const SAME = 0.6; // a piece this close to a group belongs to it
const NOT_DOCTOR = 0.6; // a whole group less like the doctor's talk than this is certainly somebody else. Single pieces vary too much to say
const MAYBE = 0.72; // up to here it may be either. Then the name only has to be no closer to that group than to the doctor
const AGAIN_MS = 8000;

const dot = (a: Print, b: Print) => a.reduce((sum, x, i) => sum + x * b[i], 0);
const unit = (a: Print) => { const n = Math.hypot(...a) || 1; return a.map((x) => x / n); };
export const average = (list: Print[]) => unit(list.reduce((sum, v) => sum.map((x, i) => x + v[i]), new Float32Array(192)));
export const like = dot;
export type { Print };

export class VoiceId {
  private worker: Worker | null = null;
  private count = 0;
  private waiting = new Map<number, (v: Print | null) => void>();
  private phrase: Print | null = null;
  private talk: Print | null = null;
  private groups: Group[] = [];
  private refused: { v: Print; at: number } | null = null;
  private heard: Int16Array[] = [];
  private loud = 0;
  private quiet = 0;
  private busy = false;
  private key = "";
  private settle: (ok: boolean) => void = () => undefined;
  private started = new Promise<boolean>((r) => { this.settle = r; });
  state: "off" | "loading" | "ready" | "failed" = "off";
  /** Something changed that the page shows. */
  changed: () => void = () => undefined;

  /** Each clinic on this computer has its own doctor. */
  use(clinic: string): void {
    this.key = `voice:${clinic}`;
    this.phrase = this.talk = null;
    this.forget();
    try {
      const s: Saved | null = JSON.parse(localStorage.getItem(this.key) ?? "null");
      if (s?.phrase.length === 192 && s.talk.length === 192) { this.phrase = Float32Array.from(s.phrase); this.talk = Float32Array.from(s.talk); void this.load(); }
    } catch { /* not taught */ }
    this.changed();
  }
  get taught() { return !!this.phrase; }
  /** The check decides. Otherwise Scribe answers everybody, as before. */
  get on() { return this.taught && this.state === "ready"; }

  load(): Promise<boolean> {
    if (this.worker) return this.started;
    this.state = "loading";
    const w = this.worker = new Worker("/voice-id/worker.js");
    const end = (ok: boolean) => { this.state = ok ? "ready" : "failed"; this.settle(ok); if (!ok) { this.waiting.forEach((f) => f(null)); this.waiting.clear(); } this.changed(); };
    w.onmessage = (e) => {
      if (typeof e.data === "string") return end(e.data === "ready");
      this.waiting.get(e.data.id)?.(e.data.v ?? null);
      this.waiting.delete(e.data.id);
    };
    w.onerror = () => end(false);
    return this.started;
  }
  async print(pcm: Int16Array): Promise<Print | null> {
    if (pcm.length < 6400 || !(await this.load())) return null;
    const id = ++this.count;
    return new Promise((r) => { this.waiting.set(id, r); this.worker!.postMessage({ id, pcm }); });
  }

  keep(phrase: Print[], talk: Print[]): void {
    this.phrase = average(phrase);
    this.talk = average(talk);
    const short = (v: Print) => Array.from(v, (x) => Math.round(x * 1e5) / 1e5);
    try { localStorage.setItem(this.key, JSON.stringify({ phrase: short(this.phrase), talk: short(this.talk) } satisfies Saved)); } catch { /* until the page is closed */ }
    this.forget();
    this.changed();
  }
  remove(): void {
    this.phrase = this.talk = null;
    try { localStorage.removeItem(this.key); } catch { /* nothing kept */ }
    this.forget();
    this.changed();
  }

  /** The voices of this visit that are not the doctor's, or may not be. */
  private get others(): { v: Print; apart: number }[] {
    return this.groups.filter((g) => g.s >= KNOWN_S && g.n >= 3).flatMap((g) => {
      const v = unit(g.sum), alike = this.talk ? dot(v, this.talk) : 0;
      return alike < NOT_DOCTOR ? [{ v, apart: APART }] : alike < MAYBE ? [{ v, apart: 0 }] : [];
    });
  }
  /** Closer to the doctor than to anybody else in this room? */
  isDoctor(v: Print, signing = false): boolean {
    if (!this.phrase) return true;
    const own = dot(v, this.phrase), others = this.others;
    return own >= (others.some((o) => o.apart) ? LEAST : signing ? TO_SIGN : ALONE) && others.every((o) => own - dot(v, o.v) >= o.apart);
  }
  /** The sound of "Hey Scribe". Said again after a refusal, both are judged together. If it cannot be judged, Scribe answers, but signs nothing. */
  async mine(name: Int16Array | null, signing = false): Promise<boolean> {
    if (!this.on) return true;
    const v = name && await this.print(name);
    if (!v) return !signing;
    const last = this.refused && Date.now() - this.refused.at < AGAIN_MS && dot(v, this.refused.v) > 0.5 ? this.refused.v : null; // the same person again
    if (this.isDoctor(v, signing) || (last && this.isDoctor(average([v, last]), signing))) { this.refused = null; return true; }
    this.refused = { v, at: Date.now() };
    return false;
  }
  /** "Sign it" or "yes": is it clearly somebody else in this room? If in doubt, it was the doctor. */
  async another(words: Int16Array | null): Promise<boolean> {
    const v = this.on && words ? await this.print(words) : null;
    if (!v || !this.phrase) return false;
    const own = Math.max(dot(v, this.phrase), this.talk ? dot(v, this.talk) : -1);
    return this.others.some((o) => dot(v, o.v) - own > (o.apart ? SURELY : PERHAPS));
  }
  /** The words of the visit show the name, but this device did not catch it: is it in the last seconds, in the doctor's voice? */
  async mineAmong(sound: Int16Array): Promise<boolean> {
    if (!this.on) return true;
    for (let at = Math.max(0, sound.length - 12800); at >= 0; at -= 4800) {
      const v = await this.print(sound.slice(at, at + 12800));
      if (v && this.isDoctor(v)) return true;
    }
    return false;
  }

  /** Ordinary talk of a visit, a tenth of a second at a time. */
  listen(pcm: Int16Array, loud: boolean): void {
    if (!this.on) return;
    if (loud || this.heard.length) this.heard.push(pcm);
    if (loud) { this.loud++; this.quiet = 0; } else this.quiet++;
    if (this.heard.length < 40 && this.quiet < 3) return;
    const enough = this.loud >= 12, frames = this.heard;
    this.heard = []; this.loud = 0;
    if (enough && !this.busy) { this.busy = true; void this.learn(join(frames)).finally(() => { this.busy = false; }); }
  }
  async learn(sound: Int16Array): Promise<void> {
    const v = await this.print(sound);
    if (!v) return;
    const s = sound.length / 16000, near = this.groups.map((g) => dot(v, unit(g.sum))), best = near.indexOf(Math.max(...near));
    if (best >= 0 && near[best] >= SAME) { const g = this.groups[best]; g.sum = g.sum.map((x, i) => x + v[i]); g.s += s; g.n++; }
    else this.groups = [...this.groups.sort((a, b) => b.s - a.s).slice(0, 11), { sum: v, s, n: 1 }];
  }
  /** The next patient: the voices of the last visit are gone. */
  forget(): void { this.groups = []; this.refused = null; this.heard = []; this.loud = this.quiet = 0; }
}

export function join(frames: Int16Array[]): Int16Array {
  const out = new Int16Array(frames.reduce((n, f) => n + f.length, 0));
  let at = 0;
  for (const f of frames) { out.set(f, at); at += f.length; }
  return out;
}

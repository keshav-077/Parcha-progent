// Scribe's ears and voice. The wake word is recognised on this device. Only after it does sound go out, for that one exchange.
import type { Command, Spoken } from "./api";
import { yes } from "./chime";
import lines from "./voice-words.json";
import { join, VoiceId } from "./voiceId";

export type Clip = keyof typeof lines;
export type EarState = "off" | "loading" | "ready" | "hearing" | "thinking" | "speaking";
export interface Do { action: "start" | "next" | "finish" | "private" | "forget" | "open" | "print" | "voice" | "home" | "copy" | "whatsapp" | "register" | "tour"; patient?: Spoken; visit?: string; mode?: string; language?: string }
export interface Desk { visit: string; recording: boolean; voice: string; language: string }
interface Events {
  state(s: EarState): void;
  /** What was said so far, and what it already tells. */
  words(c: Command): void;
  /** What Scribe is saying. */
  said(text: string): void;
  /** "Hey Scribe" was really said, not only suspected: from here on this is not part of the visit. */
  proven(): void;
  /** Do what a button would do, and report how it went. */
  act(d: Do): Promise<{ ok: boolean; why?: string; recording?: boolean }>;
  /** Save what was typed: Scribe is about to sign. */
  save(): Promise<void>;
  /** Something was changed on the server. */
  changed(): void;
  /** The exchange is over. `mine`: something was asked of Scribe. If not, what was said belongs to the visit. */
  over(mine: boolean): void;
  /** Scribe has stopped speaking: its own voice up to here is never part of the visit. */
  spoke(): void;
  /** "Hey Scribe, continue", recognised on this device while private. */
  resume(): void;
  desk(): Desk;
  note(text: string): void;
  /** Loudness from 0 to 1, for the moving bars. */
  level(v: number): void;
  /** The microphone sends nothing at all, or sound again. */
  dead(on: boolean): void;
}

const FRAME = 1600; // a tenth of a second
const IDLE_MS = 10 * 60 * 1000;
const MIC = "microphone";
const RECENT_MS = 4 * 60 * 1000; // a connection is kept ready this long after Scribe was last used
const AGAIN_MS = 8000; // "Hey Scribe" a second time within this long is certain
const READ_MS = 180000; // so long after the reading "Hey Scribe, sign it" can still sign, as on the server
const NOT_SIGNED = "That did not sound like you, so nothing was signed. Say it again, or press Sign.";
const DOCTOR_MS = 6000; // so long after "Hey Scribe" in the doctor's voice the same sentence is the doctor's
const NOT_YOU = "I did not recognise your voice. Say “Hey Scribe” again, or tap the badge.";
const STILL_PRIVATE = "Still private: that did not sound like your voice. Say it again, or press Continue.";
const SILENCE = new ArrayBuffer(FRAME * 2);

/** Raw sound: noise suppression silences quiet voices and cuts off the first sound of a word. */
export function micChoice(): MediaTrackConstraints {
  let id = "";
  try { id = localStorage.getItem(MIC) ?? ""; } catch { /* the usual one */ }
  return { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true, ...(id ? { deviceId: { ideal: id } } : {}) };
}
export function chooseMic(id: string): void { try { localStorage.setItem(MIC, id); } catch { /* used until the page is closed */ } }
export const mics = async () => (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput" && d.deviceId !== "communications");

/** Louder than the room itself. The room is judged from the last few seconds, so a silent start does not mislead it. */
export class Loudness {
  private last: number[] = [];
  is(rms: number): boolean {
    this.last = [...this.last.slice(-59), rms];
    const heard = this.last.filter((v) => v > 1e-5).sort((a, b) => a - b);
    const room = heard.length > 10 ? heard[Math.floor(heard.length * 0.2)] : 0;
    return rms > Math.max(0.0012, 1.8 * room);
  }
}
export const rmsOf = (x: Int16Array) => Math.sqrt(x.reduce((sum, v) => sum + (v / 32768) ** 2, 0) / (x.length || 1));

/** Scribe's voice: sound from the server, or the computer's own voice when that is not available. */
class Voice {
  private context: AudioContext | null = null;
  private at = 0;
  private playing = new Set<AudioBufferSourceNode>();
  private reading: Promise<void> = Promise.resolve();
  private clips = new Map<Clip, AudioBuffer>();

  /** The short answers are kept here, so they are heard at once and without internet. */
  async prepare(): Promise<void> {
    this.context ??= new AudioContext();
    await Promise.all((Object.keys(lines) as Clip[]).map(async (name) => {
      if (this.clips.has(name)) return;
      try { this.clips.set(name, await this.context!.decodeAudioData(await (await fetch(`/voice/${name}.mp3`)).arrayBuffer())); } catch { /* the computer's own voice says it */ }
    }));
  }
  clip(name: Clip): void {
    const sound = this.clips.get(name);
    if (!sound || !this.context) return this.read(lines[name].text);
    this.start(sound);
  }
  private start(buffer: AudioBuffer): void {
    const context = this.context!, node = context.createBufferSource();
    void context.resume();
    node.buffer = buffer;
    node.connect(context.destination);
    this.at = Math.max(this.at, context.currentTime + 0.05);
    node.start(this.at);
    this.at += buffer.duration;
    this.playing.add(node);
    node.onended = () => this.playing.delete(node);
  }

  play(pcm: ArrayBuffer): void {
    this.context ??= new AudioContext();
    const x = new Int16Array(pcm), buffer = this.context.createBuffer(1, x.length, 24000), out = buffer.getChannelData(0);
    for (let i = 0; i < x.length; i++) out[i] = x[i] / 32768;
    this.start(buffer);
  }
  read(text: string): void {
    if (!("speechSynthesis" in window)) return;
    this.reading = this.reading.then(() => new Promise<void>((done) => {
      const u = new SpeechSynthesisUtterance(text);
      u.lang = "en-IN";
      u.voice = speechSynthesis.getVoices().find((v) => v.lang.replace("_", "-") === "en-IN") ?? null;
      const limit = window.setTimeout(done, 3000 + text.length * 120); // some browsers never report the end
      u.onend = u.onerror = () => { window.clearTimeout(limit); done(); };
      speechSynthesis.speak(u);
    }));
  }
  async finished(): Promise<void> {
    await this.reading;
    const left = this.context ? this.at - this.context.currentTime : 0;
    if (left > 0) await new Promise((r) => window.setTimeout(r, left * 1000 + 150)); // and the echo in the room
  }
  stop(): void {
    this.playing.forEach((n) => { try { n.stop(); } catch { /* already over */ } });
    this.playing.clear();
    this.at = 0;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }
}

export class Ears {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;
  private worker: Worker | null = null;
  private engineReady = false;
  private socket: WebSocket | null = null;
  private voice = new Voice();
  private recent: Int16Array[] = [];
  private voiced: boolean[] = []; // which of them hold sound
  private quietSince = 0; // the tick at which Scribe last stopped speaking
  private unsigned = false; // the last yes was the patient's
  private doctorAt = 0; // "Hey Scribe" was said in the doctor's voice, or the badge was tapped
  private kept: Int16Array[] = []; // since the wake word
  private sent = 0;
  private lead = 0;
  private began = 0; // frames before the wake that hold the wake word
  private pause = 0; // where the last pause began: speech after it belongs to the visit, if one is started
  private spoken = 0;
  private quiet = 0;
  private zeros = 0;
  private loud = new Loudness();
  private heardAt = 0;
  private turn = 0;
  private guarded = false;
  private toned = false; // the doctor has heard that Scribe heard
  private past = 0; // tenths of a second since the wake word, and how many of them held sound
  private more = 0;
  private agree = 0; // tenths of a second in which a second listener may agree
  private spare: WebSocket | null = null; // connected before it is needed; no sound goes through it until "Hey Scribe"
  private used = 0;
  private named = 0; // when "Hey Scribe" was last heard, or the last exchange ended
  private doubt = 0; // when it was heard but not confirmed
  private acting = 0;
  private lonely = false; // this server keeps no connections ready
  readonly who = new VoiceId();
  /** While the doctor teaches or tries their voice, "Hey Scribe" goes there and Scribe does not answer. */
  lesson: { name(sound: Int16Array): void; frame(pcm: Int16Array, loud: boolean): void } | null = null;
  private name: Int16Array | null = null; // the sound of the last "Hey Scribe"
  private tick = 0;
  private judging = false;
  private soon = false; // the second listener agreed while the voice was still being compared
  private refusedAt = 0;
  private readAt = 0; // the prescription was read aloud and waits to be signed
  private replied = false; // Scribe has spoken in this conversation: a new "Hey Scribe" in it counts for signing
  /** The visit Scribe is asking about after it ended. */
  reviewing = "";
  state: EarState = "off";
  recording = false;

  constructor(private events: Events) {}

  private set(s: EarState) { if (this.state !== s) { if (this.state === "speaking") { this.quietSince = this.tick; this.doctorAt = 0; } this.state = s; this.events.state(s); } }
  get talking() { return this.state === "hearing" || this.state === "thinking" || this.state === "speaking"; }

  async on(): Promise<void> {
    if (this.state !== "off") return;
    const turn = ++this.turn;
    this.set("loading");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: micChoice() });
      if (turn !== this.turn) { stream.getTracks().forEach((t) => t.stop()); return; } // turned off while the browser was asking
      this.stream = stream;
      this.context = new AudioContext();
      await this.context.audioWorklet.addModule("/capture-worklet.js");
      if (turn !== this.turn || !this.context) return;
      this.node = new AudioWorkletNode(this.context, "capture");
      this.context.createMediaStreamSource(stream).connect(this.node);
      this.node.connect(this.context.destination);
      this.node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => this.frame(new Int16Array(e.data));
      stream.getAudioTracks()[0].onended = () => { this.off(); this.events.note("The microphone was disconnected."); };
      if (this.context.state === "suspended") await Promise.race([this.context.resume(), new Promise((r) => setTimeout(r, 1000))]);
      this.heardAt = Date.now();
      this.zeros = 0;
      this.worker ??= this.engine();
      this.worker.postMessage(this.guarded ? "private" : "open");
      if (this.engineReady) this.set("ready");
      void this.voice.prepare();
      this.used = Date.now();
      this.keepReady();
    } catch (e) {
      if (turn !== this.turn) return;
      this.off();
      this.events.note((e as Error).name === "NotAllowedError" ? "The browser is blocking the microphone. Click the lock icon beside the address and allow it." : "No microphone was found.");
    }
  }

  private engine(): Worker {
    const w = new Worker("/wake/worker.js");
    const settle = (note?: string) => { this.engineReady = true; if (this.state === "loading" && this.stream) this.set("ready"); if (note) this.events.note(note); };
    w.onmessage = (e) => {
      if (e.data?.name) this.name = e.data.name;
      else if (typeof e.data === "number") void this.called_(e.data);
      else if (e.data === "sure") { if (this.judging) this.soon = true; else if (Date.now() - this.refusedAt > 2000) this.sure(); }
      else if (e.data === "continue") void this.mine(STILL_PRIVATE).then((ok) => { if (ok && this.guarded) this.events.resume(); });
      else if (e.data === "name") void this.mine(STILL_PRIVATE).then((ok) => { if (ok) void this.askToContinue(); });
      else if (e.data !== "pong") settle(e.data === "failed" ? "This browser cannot hear “Hey Scribe” by itself. Tap the badge, then speak." : undefined);
    };
    w.onerror = () => settle("“Hey Scribe” could not be loaded. Tap the badge, then speak.");
    return w;
  }

  /** Synchronous: the microphone is released when this returns. */
  off(): void {
    this.turn++;
    this.letGo();
    if (this.node) { this.node.port.onmessage = null; this.node.port.postMessage("close"); this.node.disconnect(); }
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.context?.close().catch(() => undefined);
    this.hangUp();
    this.worker?.postMessage("reset");
    this.node = null; this.stream = null; this.context = null;
    this.recent = []; this.voiced = []; this.kept = [];
    this.events.level(0);
    this.events.dead(false);
    this.set("off");
  }

  /** Private: this device listens for "Hey Scribe, continue" and nothing else. No sound leaves it. */
  guard(on: boolean): void {
    if (this.guarded === on) return;
    this.guarded = on;
    if (on) { this.letGo(); this.hangUp(); this.voice.stop(); this.kept = []; this.recent = []; this.voiced = []; if (this.talking) this.set("ready"); }
    this.worker?.postMessage(on ? "private" : "open");
  }

  /** Another microphone was chosen. */
  async change(id: string): Promise<void> { chooseMic(id); if (this.state === "off") return; this.off(); await this.on(); }

  /** Is it the voice that was taught? If not, nothing is sent and nothing happens; what was said stays in the visit. */
  private async mine(note: string): Promise<boolean> {
    if (await this.who.mine(this.name, Date.now() - this.readAt < READ_MS)) return true;
    this.refusedAt = this.named = Date.now();
    this.events.note(note);
    return false;
  }
  /** This device heard "Hey Scribe". */
  private async called_(ago: number): Promise<void> {
    if (this.lesson) { if (this.name) this.lesson.name(this.name); return; }
    if (this.guarded || this.judging) return;
    const inside = this.inside; // it is listening already, and is called again: "Hey Scribe, sign it"
    if (!inside && this.talking && this.toned && this.state !== "speaking" && !this.writing) return;
    this.judging = true;
    this.soon = false;
    const at = this.tick, ok = await this.mine(NOT_YOU);
    this.judging = false;
    if (!ok || this.guarded) return;
    this.doctorAt = Date.now();
    if (inside) return;
    this.wake(ago + this.tick - at);
    if (this.soon) this.sure();
  }

  /** The wake word, a tap on the badge, or "Hey Scribe" seen in the live words of a visit. Also interrupts Scribe. */
  wake(ago = 0, sure = false): void {
    const now = Date.now(), again = !sure && now - this.doubt > 1000 && now - this.doubt < AGAIN_MS;
    // While it is not certain that Scribe was called, or while the page is being written, the name is still listened for.
    if (this.guarded || !(this.state === "ready" || this.state === "speaking" || (this.talking && ((again && !this.toned) || this.writing)))) return;
    this.named = now;
    this.doubt = sure || again ? 0 : now;
    this.reviewing = "";
    this.voice.stop();
    this.began = Math.min(this.recent.length, ago + 7);
    this.kept = this.recent.slice(-Math.max(10, this.began));
    this.agree = 4;
    this.past = sure ? 99 : 0;
    this.more = 0;
    this.call({ sure: sure ? "1" : "0" });
    if (again) this.sure();
  }
  /** The transcript of the visit shows "Hey Scribe". The device has usually heard it a second before: then this is the same one. */
  called(): void {
    if (this.lesson || Date.now() - this.named <= AGAIN_MS) return;
    if (!this.who.on) return this.wake(15, true);
    const at = this.tick;
    this.named = Date.now();
    void this.who.mineAmong(join(this.recent)).then((ok) => { if (ok) { this.wake(15 + this.tick - at, true); this.doctorAt = Date.now(); } else this.events.note(NOT_YOU); });
  }

  /** What was said last, without the pause after it. */
  private lastWords(): Int16Array | null {
    const from = Math.max(0, this.recent.length - (this.tick - this.quietSince));
    let end = this.recent.length;
    while (end > from && !this.voiced[end - 1]) end--;
    let at = end;
    for (let gap = 0; at > from && gap < 6; at--) gap = this.voiced[at - 1] ? 0 : gap + 1;
    while (at < end && !this.voiced[at]) at++;
    return end > at ? join(this.recent.slice(Math.max(0, at - 1), end + 1)) : null;
  }
  /** Before signing: what was typed is saved, and it was not clearly the patient who said it. */
  private async mayNotSign(): Promise<boolean> {
    const words = Date.now() - this.doctorAt < DOCTOR_MS ? null : this.lastWords();
    const [other] = await Promise.all([this.who.another(words), this.events.save().catch(() => undefined)]);
    this.unsigned = other;
    return other;
  }

  /** It was certainly "Hey Scribe". */
  private sure(): void {
    if (!this.talking) return;
    this.doubt = 0;
    this.tone();
    this.tell("sure");
    this.events.proven();
  }
  /** Scribe has asked or read something and waits. "Hey Scribe … sign it": the pause after the name already looks like the end, so the name is still listened for then. */
  private get inside() { return this.replied && !this.writing && (this.state === "hearing" || this.state === "thinking"); }
  private get writing() { return this.reviewing !== "" && this.state === "thinking"; }

  /** Private, and only the name was said. Nothing is sent; sound is not even listened to while Scribe speaks, or it would answer itself. */
  private async askToContinue(): Promise<void> {
    if (!this.guarded || this.state !== "ready") return;
    this.set("speaking");
    this.voice.clip("held");
    await this.voice.finished();
    if (!this.stream) return;
    if (!this.socket) this.set("ready");
    if (!this.guarded) return;
    this.worker?.postMessage("ask");
  }
  /** The doctor has moved on: no more questions about the last visit. */
  leave(): void {
    if (!this.reviewing || this.acting) return;
    this.reviewing = "";
    if (!this.talking) return;
    this.voice.stop();
    this.over(true);
  }

  private tell(type: string): void { // also before the connection stands
    const s = this.socket, body = JSON.stringify({ type });
    if (s?.readyState === WebSocket.OPEN) s.send(body);
    else s?.addEventListener("open", () => s.send(body), { once: true });
  }

  /** "I heard you", from this computer, before anything has gone over the internet. */
  private tone(): void {
    if (this.toned || this.state === "ready" || this.state === "off") return;
    this.toned = true;
    yes();
  }

  /** Opens the next conversation's connection ahead of time. */
  private keepReady(): void {
    if (this.lonely || this.spare || this.guarded || !this.stream || Date.now() - this.used > RECENT_MS) return;
    const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/v1/assistant?spare=1`);
    s.binaryType = "arraybuffer";
    const born = Date.now();
    s.onclose = () => { if (this.spare === s) { this.spare = null; if (Date.now() - born > 20000) this.keepReady(); else this.lonely = true; } }; // refused at once: connect when needed, as before
    this.spare = s;
  }
  private letGo(): void {
    const s = this.spare;
    this.spare = null;
    if (s) { s.onclose = null; s.close(); }
  }

  /** The visit has ended: Scribe says what is missing and offers to sign. */
  review(visit: string): boolean {
    if (this.guarded || this.lesson || this.state !== "ready") return false;
    this.began = 0;
    this.kept = [];
    this.reviewing = visit;
    this.call({ sure: "1", review: "1" }, visit);
    return true;
  }

  private hangUp(): void {
    const s = this.socket;
    this.socket = null;
    if (s) { s.onmessage = s.onclose = s.onopen = null; s.close(); }
  }

  private call(how: Record<string, string>, visit?: string): void {
    this.hangUp();
    this.lead = this.kept.length;
    this.pause = this.spoken = this.quiet = this.sent = 0;
    if (how.review || how.sure === "1") { this.agree = 0; this.worker?.postMessage("reset"); }
    this.toned = this.replied = false;
    this.used = Date.now();
    const d = this.events.desk();
    this.set(how.review ? "thinking" : "hearing");
    const q = new URLSearchParams({ ...how, visit: visit ?? d.visit, recording: d.recording ? "1" : "0", voice: d.voice, language: d.language });
    const made = !how.review && this.spare?.readyState === WebSocket.OPEN ? this.spare : null;
    if (made) this.spare = null;
    const s = made ?? new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/v1/assistant?${q}`);
    s.binaryType = "arraybuffer";
    this.socket = s;
    if (how.sure === "1" && !how.review) { this.tone(); this.events.proven(); }
    if (made) made.send(JSON.stringify({ type: "begin", visit: visit ?? d.visit, recording: d.recording, voice: d.voice, language: d.language, sure: how.sure === "1" }));
    s.onopen = () => this.pour();
    if (made) this.pour();
    s.onmessage = (e) => void this.told(s, e.data);
    s.onclose = () => { if (this.socket === s) this.over(); };
  }

  private async told(s: WebSocket, data: string | ArrayBuffer): Promise<void> {
    if (this.socket !== s) return;
    const manner = this.events.desk().voice, mute = manner === "off";
    if (typeof data !== "string") { if (!mute) { this.set("speaking"); this.voice.play(data); } return; }
    const m = JSON.parse(data);
    const reply = (body: object) => { if (s.readyState === WebSocket.OPEN) s.send(JSON.stringify(body)); };
    if (m.type === "heard") this.events.words({ action: m.action, patient: m.patient, heard: m.text });
    else if (m.type === "proven") { this.doubt = 0; this.tone(); this.events.proven(); }
    else if ((m.type === "thinking" || m.type === "hearing") && this.state !== "speaking") {
      this.set(m.type);
      if (this.unsigned && m.type === "hearing") { this.unsigned = false; this.events.note(NOT_SIGNED); } // now: a note from before is cleared when it listens again
    }
    else if (m.type === "clip") await this.short(s, m.name, manner);
    else if (m.type === "said") { this.reads(m.text); this.events.said(m.text); }
    else if (m.type === "hush") this.voice.stop();
    else if (m.type === "changed") { this.readAt = 0; this.events.changed(); }
    else if (m.type === "read") { this.reads(m.text); this.events.said(m.text); if (!mute) { this.set("speaking"); this.voice.read(m.text); } }
    else if (m.type === "whose") reply({ type: "did", id: m.id, ok: !(await this.mayNotSign()) });
    else if (m.type === "do") {
      if (["start", "next", "open", "home"].includes(m.action)) this.reviewing = ""; // moving on because the doctor said so
      this.acting++;
      try { reply({ type: "did", id: m.id, ...await this.events.act(m as Do) }); } finally { this.acting--; }
    }
    else if (m.type === "turn") {
      await this.voice.finished();
      if (this.socket !== s) return;
      this.events.spoke();
      this.quiet = this.spoken = 0;
      this.replied = true;
      if (m.asking || m.listen) this.set("hearing");
      reply({ type: "played", asking: m.asking });
    } else if (m.type === "end") {
      this.socket = null;
      s.onclose = null;
      s.close();
      await this.voice.finished();
      if (m.note) this.events.note(m.note);
      if (!this.socket) this.over(m.mine !== false);
    }
  }

  private reads(text: string): void { if (/sign it( anyway)?\W*$/i.test(text)) this.readAt = Date.now(); }

  /** One of the kept answers. When the doctor wants Scribe to speak less, a tone does for those that only confirm. */
  private async short(s: WebSocket, name: Clip, manner: string): Promise<void> {
    if (manner === "off" || (manner === "less" && name !== "again")) { if (name !== "moment") yes(); }
    else {
      this.reads(lines[name].text);
      this.events.said(lines[name].text);
      this.set("speaking");
      this.voice.clip(name);
      await this.voice.finished();
    }
    if (this.socket !== s) return;
    this.events.spoke();
    this.quiet = this.spoken = 0;
    this.set(name === "moment" ? "thinking" : "hearing");
    if (s.readyState === WebSocket.OPEN) s.send(JSON.stringify({ type: "played", clip: name }));
  }

  private over(mine = true): void {
    this.hangUp();
    this.named = Date.now();
    this.reviewing = "";
    this.kept = [];
    if (this.stream && this.talking) this.set("ready");
    this.used = Date.now();
    this.keepReady();
    this.events.over(mine);
  }

  private pour(): void {
    if (this.socket?.readyState !== WebSocket.OPEN) return;
    // Scribe must not hear itself, so silence is sent while it speaks.
    for (; this.sent < this.kept.length; this.sent++) this.socket.send(this.state === "speaking" ? SILENCE : this.kept[this.sent].buffer as ArrayBuffer);
  }

  private frame(pcm: Int16Array): void {
    const rms = rmsOf(pcm), loud = this.loud.is(rms);
    this.events.level(Math.min(1, rms * 9));
    if (loud) this.heardAt = Date.now();
    this.zeros = rms < 1e-5 ? this.zeros + 1 : 0;
    if (this.zeros === 60) this.events.dead(true);
    else if (!this.zeros) this.events.dead(false);
    this.tick++;
    this.lesson?.frame(pcm, loud);
    if (this.recording && !this.guarded && this.state === "ready") this.who.listen(pcm, loud);
    this.recent.push(pcm);
    this.voiced.push(loud);
    if (this.recent.length > 40) { this.recent.shift(); this.voiced.shift(); }
    const listen = this.guarded ? this.state === "ready" : this.state === "ready" || this.state === "speaking" || this.agree > 0 || this.writing || (this.talking && !this.toned) || this.inside;
    if (listen) { this.agree--; this.worker?.postMessage(pcm.slice().buffer); }
    if (this.state === "ready") {
      if (!this.recording && !this.guarded && Date.now() - this.heardAt > IDLE_MS) { this.off(); this.events.note("Ten quiet minutes, so the microphone was turned off."); }
      return;
    }
    if (!this.talking || this.guarded) return;
    this.kept.push(pcm);
    this.pour();
    if (this.state === "speaking") return;
    if (loud) { this.spoken++; this.quiet = 0; } else this.quiet++;
    if (this.quiet === 5) this.pause = this.kept.length;
    if (this.past < 7) { // was anything said after "Hey Scribe"? If not, it is answered without asking the model
      if (loud) this.more++;
      if (++this.past === 7 && this.more < 2) this.tell("alone");
    }
    if (this.spoken >= 3 && this.quiet === 9) { // the server judges pauses by itself; this is for when it cannot
      this.spoken = 0;
      if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ type: "quiet" }));
    }
  }

  /** Samples since just before the wake word: what must not stay in the visit that was being recorded. */
  since(): number { return (Math.max(0, this.kept.length - this.lead) + this.began) * FRAME; }
  /** What was said after the command, so that the first words of a visit are not lost. */
  after(): Int16Array[] { return this.pause ? this.kept.slice(this.pause).map((f) => f.slice()) : []; }
  source(): MediaStream | undefined { return this.stream?.active ? this.stream.clone() : undefined; }
}

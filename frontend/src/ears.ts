// Scribe's ears and voice. The wake word is recognised on this device. Only after it does sound go out, for that one exchange.
import type { Command, Spoken } from "./api";
export type EarState = "off" | "loading" | "ready" | "hearing" | "thinking" | "speaking";
export interface Do { action: "start" | "next" | "finish" | "private" | "forget" | "open" | "print" | "voice"; patient?: Spoken; visit?: string; mode?: string; language?: string }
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
  /** Something was changed on the server. */
  changed(): void;
  /** The exchange is over. */
  over(): void;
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

  play(pcm: ArrayBuffer): void {
    this.context ??= new AudioContext();
    const x = new Int16Array(pcm), buffer = this.context.createBuffer(1, x.length, 24000), out = buffer.getChannelData(0);
    for (let i = 0; i < x.length; i++) out[i] = x[i] / 32768;
    const node = this.context.createBufferSource();
    node.buffer = buffer;
    node.connect(this.context.destination);
    this.at = Math.max(this.at, this.context.currentTime + 0.05);
    node.start(this.at);
    this.at += buffer.duration;
    this.playing.add(node);
    node.onended = () => this.playing.delete(node);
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
    if (left > 0) await new Promise((r) => window.setTimeout(r, left * 1000 + 250)); // and the echo in the room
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
  state: EarState = "off";
  recording = false;

  constructor(private events: Events) {}

  private set(s: EarState) { if (this.state !== s) { this.state = s; this.events.state(s); } }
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
      if (typeof e.data === "number") this.wake(e.data);
      else if (e.data === "continue") { if (this.guarded) this.events.resume(); }
      else if (e.data !== "pong") settle(e.data === "failed" ? "This browser cannot hear “Hey Scribe” by itself. Tap the badge, then speak." : undefined);
    };
    w.onerror = () => settle("“Hey Scribe” could not be loaded. Tap the badge, then speak.");
    return w;
  }

  /** Synchronous: the microphone is released when this returns. */
  off(): void {
    this.turn++;
    if (this.node) { this.node.port.onmessage = null; this.node.port.postMessage("close"); this.node.disconnect(); }
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.context?.close().catch(() => undefined);
    this.hangUp();
    this.worker?.postMessage("reset");
    this.node = null; this.stream = null; this.context = null;
    this.recent = []; this.kept = [];
    this.events.level(0);
    this.events.dead(false);
    this.set("off");
  }

  /** Private: this device listens for "Hey Scribe, continue" and nothing else. No sound leaves it. */
  guard(on: boolean): void {
    if (this.guarded === on) return;
    this.guarded = on;
    if (on) { this.hangUp(); this.voice.stop(); this.kept = []; this.recent = []; if (this.talking) this.set("ready"); }
    this.worker?.postMessage(on ? "private" : "open");
  }

  /** Another microphone was chosen. */
  async change(id: string): Promise<void> { chooseMic(id); if (this.state === "off") return; this.off(); await this.on(); }

  /** The wake word, a tap on the badge, or "Hey Scribe" seen in the live words of a visit. Also interrupts Scribe. */
  wake(ago = 0, sure = false): void {
    if (this.guarded || !(this.state === "ready" || this.state === "speaking")) return;
    this.voice.stop();
    this.began = Math.min(this.recent.length, ago + 7);
    this.kept = this.recent.slice(-Math.max(10, this.began));
    this.call({ sure: sure ? "1" : "0" });
  }

  /** The visit has ended: Scribe says what is missing and offers to sign. */
  review(visit: string): boolean {
    if (this.guarded || this.state !== "ready") return false;
    this.began = 0;
    this.kept = [];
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
    this.worker?.postMessage("reset");
    const d = this.events.desk();
    this.set(how.review ? "thinking" : "hearing");
    const q = new URLSearchParams({ ...how, visit: visit ?? d.visit, recording: d.recording ? "1" : "0", voice: d.voice, language: d.language });
    const s = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/v1/assistant?${q}`);
    s.binaryType = "arraybuffer";
    this.socket = s;
    if (how.sure === "1" && !how.review) this.events.proven();
    s.onopen = () => {
      if (this.state === "thinking" && !how.review) { this.set("hearing"); this.pour(); this.set("thinking"); s.send(JSON.stringify({ type: "quiet" })); } // it was all said while connecting
      else this.pour();
    };
    s.onmessage = (e) => void this.told(s, e.data);
    s.onclose = () => { if (this.socket === s) this.over(); };
  }

  private async told(s: WebSocket, data: string | ArrayBuffer): Promise<void> {
    if (this.socket !== s) return;
    const mute = this.events.desk().voice === "off";
    if (typeof data !== "string") { if (!mute) { this.set("speaking"); this.voice.play(data); } return; }
    const m = JSON.parse(data);
    const reply = (body: object) => { if (s.readyState === WebSocket.OPEN) s.send(JSON.stringify(body)); };
    if (m.type === "heard") this.events.words({ action: m.action, patient: m.patient, heard: m.text });
    else if (m.type === "proven") this.events.proven();
    else if (m.type === "said") this.events.said(m.text);
    else if (m.type === "hush") this.voice.stop();
    else if (m.type === "changed") this.events.changed();
    else if (m.type === "read") { this.events.said(m.text); if (!mute) { this.set("speaking"); this.voice.read(m.text); } }
    else if (m.type === "do") reply({ type: "did", id: m.id, ...await this.events.act(m as Do) });
    else if (m.type === "turn") {
      await this.voice.finished();
      if (this.socket !== s) return;
      this.quiet = this.spoken = 0;
      if (m.asking) this.set("hearing");
      reply({ type: "played", asking: m.asking });
    } else if (m.type === "end") {
      this.socket = null;
      s.onclose = null;
      s.close();
      await this.voice.finished();
      if (!this.socket) this.over();
    }
  }

  private over(): void {
    this.hangUp();
    this.kept = [];
    if (this.stream && this.talking) this.set("ready");
    this.events.over();
  }

  private pour(): void {
    if (this.socket?.readyState !== WebSocket.OPEN) return;
    if (this.state === "thinking") return; // the doctor has stopped: only room noise now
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
    this.recent.push(pcm);
    if (this.recent.length > 40) this.recent.shift();
    if (this.state === "ready" || this.state === "speaking") this.worker?.postMessage(pcm.slice().buffer);
    if (this.state === "ready") {
      if (!this.recording && !this.guarded && Date.now() - this.heardAt > IDLE_MS) { this.off(); this.events.note("Ten quiet minutes, so the microphone was turned off."); }
      return;
    }
    if (!this.talking) return;
    this.kept.push(pcm);
    this.pour();
    if (this.state === "speaking") return;
    if (loud) { this.spoken++; this.quiet = 0; if (this.state === "thinking" && this.spoken > 2) { this.sent = Math.max(this.sent, this.kept.length - 6); this.set("hearing"); } } else this.quiet++;
    if (this.quiet === 5) this.pause = this.kept.length;
    if (this.state === "hearing" && this.spoken >= 3 && this.quiet === 9) {
      this.spoken = 0;
      this.set("thinking");
      if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ type: "quiet" }));
    }
  }

  /** Samples since just before the wake word: what must not stay in the visit that was being recorded. */
  since(): number { return (Math.max(0, this.kept.length - this.lead) + this.began) * FRAME; }
  /** What was said after the command, so that the first words of a visit are not lost. */
  after(): Int16Array[] { return this.pause ? this.kept.slice(this.pause).map((f) => f.slice()) : []; }
  source(): MediaStream | undefined { return this.stream?.active ? this.stream.clone() : undefined; }
}

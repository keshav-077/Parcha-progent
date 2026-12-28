// Microphone capture with a local gate: when it closes, the microphone is released before any network call.
import { post, type Spoken } from "./api";
import { micChoice } from "./ears";
import * as spool from "./spool";

export interface Grant { epoch: number; grant_version: number }
export interface Events {
  text(turn: number, text: string, done: boolean, person?: Spoken): void;
  /** Someone asked for privacy aloud. Words from `words` onwards in that turn are not kept. */
  spoken(turn: number, words: number): void;
  /** It may have been such a request: nothing is sent until this is settled. */
  unsure(on: boolean): void;
  /** "Next patient, please" was said while this visit is still recorded: nothing is sent until this is settled. */
  another(on: boolean): void;
  liveOff(): void;
  /** A sentence could not be checked for a request for privacy. */
  deaf(): void;
  problem(message: string): void;
  online(on: boolean): void;
  level(rms: number): void;
  stopped(): void;
  /** Nothing audible for a while, or sound again. */
  silent(on: boolean): void;
}

/** How much this device recorded in each stretch. Kept across a reload so a shortfall can be reported, never hidden. */
const countKey = (visit: string) => `recorded:${visit}`;
export function counted(visit: string): Record<string, number> {
  try { return JSON.parse(localStorage.getItem(countKey(visit)) ?? "{}"); } catch { return {}; }
}
function count(visit: string, epoch: number, samples: number) {
  try { localStorage.setItem(countKey(visit), JSON.stringify({ ...counted(visit), [epoch]: samples })); } catch { /* storage full: the server still counts gaps */ }
}
export function forget(visit: string) {
  try { localStorage.removeItem(countKey(visit)); localStorage.removeItem(heldKey(visit)); } catch { /* nothing to remove */ }
}

/** Where a possible request for privacy began. Kept across a reload, because an unanswered question means private. */
interface Held { epoch: number; cutoff: number }
const heldKey = (visit: string) => `held:${visit}`;
function heldBefore(visit: string): Held | null {
  try { return JSON.parse(localStorage.getItem(heldKey(visit)) ?? "null"); } catch { return null; }
}
/** Destroy what this device still has from a cutoff onwards. */
export async function cut(visit: string, epoch: number, cutoff: number): Promise<void> {
  count(visit, epoch, Math.min(cutoff, counted(visit)[epoch] ?? cutoff));
  await spool.purge(visit, epoch, cutoff);
}

/** Send whatever an earlier page left on this device. Resolves false if it could not be delivered. */
export async function recover(visit: string): Promise<boolean> {
  const held = heldBefore(visit);
  if (held) {
    await cut(visit, held.epoch, held.cutoff);
    try { await post(`/v1/visits/${visit}/pause`, { epoch: held.epoch, cutoff_sample: held.cutoff }); } catch { return false; }
    localStorage.removeItem(heldKey(visit));
  }
  if (!(await spool.pending(visit)).length) return true;
  const none = () => undefined;
  const r = new Recorder(visit, { text: none, spoken: none, unsure: none, another: none, liveOff: none, deaf: none, problem: none, online: none, level: none, stopped: none, silent: none });
  r.connect();
  const ok = await r.flush(12000);
  r.dispose();
  return ok;
}

async function sha256(buffer: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export class Recorder {
  private context: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private socket: WebSocket | null = null;
  private gate = false;
  private disposed = false;
  private seq = 0;
  private chain: Promise<unknown> = Promise.resolve();
  private retry: number | undefined;
  samples = 0;
  private quietSince = 0;
  private lock: WakeLockSentinel | null = null;
  /** The doctor may be talking to Scribe. It is still recorded; if it really was for Scribe, that stretch is silenced afterwards. */
  private hushed = false;
  get hush() { return this.hushed; }
  set hush(on: boolean) {
    this.hushed = on;
    if (on) this.goOn(); // a question about privacy raised by "Hey Scribe" itself is settled
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(on ? "aside" : "back");
  }
  grant: Grant | null = null;
  held: Held | null = null;

  constructor(private session: string, private events: Events) {}

  get capturing() {
    return this.gate;
  }

  /** `earlier`: what was said between the spoken command to start and this moment. */
  async start(grant: Grant, source?: MediaStream, earlier?: () => Int16Array[]): Promise<void> {
    this.grant = grant;
    this.seq = 0;
    this.samples = 0;
    this.stream = source ?? await navigator.mediaDevices.getUserMedia({
      audio: micChoice(),
    });
    this.context = new AudioContext();
    await this.context.audioWorklet.addModule("/capture-worklet.js");
    this.node = new AudioWorkletNode(this.context, "capture");
    this.context.createMediaStreamSource(this.stream).connect(this.node);
    this.node.connect(this.context.destination); // the processor writes no output, so nothing is played
    this.gate = true;
    this.quietSince = Date.now();
    void this.stayAwake();
    document.addEventListener("visibilitychange", this.stayAwake);
    for (const f of earlier?.() ?? []) this.frame(f.buffer as ArrayBuffer);
    this.node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => this.frame(e.data);
    this.stream.getAudioTracks()[0].onended = () => {
      this.stopMic();
      this.events.stopped();
      this.events.problem("The microphone was disconnected. Nothing is being recorded now.");
    };
    // Sound may already be flowing while this promise never settles: the page must not wait for it and look switched off.
    if (this.context.state === "suspended") await Promise.race([this.context.resume(), new Promise((r) => setTimeout(r, 1000))]);
    this.connect();
  }

  /** A phone that sleeps stops the microphone. The lock is lost when the page is hidden, so it is asked for again. */
  private stayAwake = async () => {
    if (!this.gate || document.visibilityState !== "visible" || !("wakeLock" in navigator)) return;
    try { this.lock = await navigator.wakeLock.request("screen"); } catch { /* battery saver: recording still works */ }
  };

  /** Synchronous: after this returns the microphone is released and no more samples are accepted. */
  stopMic(): number {
    this.gate = false;
    document.removeEventListener("visibilitychange", this.stayAwake);
    void this.lock?.release().catch(() => undefined);
    this.lock = null;
    if (this.grant && this.samples) count(this.session, this.grant.epoch, this.samples);
    if (this.node) {
      this.node.port.onmessage = null;
      this.node.port.postMessage("close");
      this.node.disconnect();
    }
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.context?.close().catch(() => undefined);
    this.node = null;
    this.stream = null;
    this.context = null;
    return this.samples;
  }

  private hold(at: Held, next = false): void {
    if (this.held) return; // one question at a time
    this.held = at;
    try { localStorage.setItem(heldKey(this.session), JSON.stringify(at)); } catch { /* the pause on this page still works */ }
    (next ? this.events.another : this.events.unsure)(true);
  }
  private settled(): void { this.events.unsure(false); this.events.another(false); }

  /** It was not a request: send what was kept back, in order, and carry on. */
  goOn(tell = true): void {
    if (!this.held) return;
    this.settled();
    this.chain = this.chain.then(async () => {
      this.held = null;
      try { localStorage.removeItem(heldKey(this.session)); } catch { /* nothing to remove */ }
      if (tell && this.socket?.readyState === WebSocket.OPEN) this.socket.send("go_on");
      await this.resend();
    });
  }

  /** The end of what may be kept: earlier than the last sample if a question about privacy is still open, or a command ended it. */
  settle(less = 0): number {
    const end = Math.max(0, Math.min(this.held?.cutoff ?? this.samples, this.samples - less));
    this.samples = Math.min(this.samples, end);
    if (this.held) {
      this.held = null;
      this.settled();
      try { localStorage.removeItem(heldKey(this.session)); } catch { /* nothing to remove */ }
    }
    return end;
  }

  private kept(f: { epoch: number; start: number; count: number }): boolean {
    return !!this.held && f.epoch === this.held.epoch && f.start + f.count > this.held.cutoff;
  }

  private frame(pcm: ArrayBuffer): void {
    if (!this.gate || !this.grant) return;
    const meta = {
      session: this.session, epoch: this.grant.epoch, grant: this.grant.grant_version,
      seq: this.seq++, start: this.samples, count: pcm.byteLength / 2,
    };
    this.samples += meta.count;
    if (meta.seq % 10 === 0) count(this.session, meta.epoch, this.samples);
    const wave = new Int16Array(pcm);
    const rms = Math.sqrt(wave.reduce((sum, v) => sum + (v / 32768) ** 2, 0) / (wave.length || 1));
    this.events.level(rms);
    if (rms > 0.0025) {
      if (this.quietSince === 0) this.events.silent(false);
      this.quietSince = Date.now();
    } else if (this.quietSince && Date.now() - this.quietSince > 8000) {
      this.quietSince = 0;
      this.events.silent(true);
    }
    this.chain = this.chain
      .then(async () => {
        await spool.put(meta, pcm);
        await this.send(meta, pcm);
      })
      .catch(() => this.events.problem("Audio could not be buffered on this device."));
  }

  private async send(f: { epoch: number; grant: number; seq: number; start: number; count: number }, pcm: ArrayBuffer) {
    if (this.socket?.readyState !== WebSocket.OPEN || this.kept(f)) return;
    const header = new TextEncoder().encode(JSON.stringify({
      epoch: f.epoch, grant_version: f.grant, seq: f.seq, start_sample: f.start, sample_count: f.count,
      checksum: await sha256(pcm),
    }));
    const message = new Uint8Array(4 + header.length + pcm.byteLength);
    new DataView(message.buffer).setUint32(0, header.length, true);
    message.set(header, 4);
    message.set(new Uint8Array(pcm), 4 + header.length);
    this.socket.send(message);
  }

  connect(): void {
    if (this.disposed || (this.socket && this.socket.readyState <= WebSocket.OPEN)) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${scheme}://${location.host}/v1/visits/${this.session}/audio-stream`);
    this.socket = socket;
    socket.onopen = () => {
      this.events.online(true);
      void this.resend();
    };
    socket.onclose = () => {
      if (this.disposed) return;
      this.events.online(false);
      window.clearTimeout(this.retry);
      this.retry = window.setTimeout(() => this.connect(), 1500);
    };
    socket.onmessage = (e) => void this.receive(JSON.parse(e.data));
  }

  private async receive(m: { type: string; [k: string]: any }): Promise<void> {
    if (m.type === "saved") await spool.remove(this.session, m.epoch, m.seq);
    else if (m.type === "text") this.events.text(m.turn, m.text, m.done, m.person);
    else if (m.type === "live_off") this.events.liveOff();
    else if (m.type === "deaf") this.events.deaf();
    else if (m.type === "stopped") {
      this.stopMic();
      this.settle();
      this.samples = Math.min(this.samples, m.cutoff_sample);
      this.events.spoken(m.turn, m.words);
      await this.chain;
      await cut(this.session, m.epoch, m.cutoff_sample);
    } else if (m.type === "hold" || m.type === "next") {
      if (this.gate && this.grant?.epoch === m.epoch) this.hold({ epoch: m.epoch, cutoff: m.cutoff_sample }, m.type === "next");
    } else if (m.type === "go_on") {
      this.goOn(false);
    } else if (m.type === "refused") {
      if (m.seq !== undefined && m.seq !== null) await spool.remove(this.session, m.epoch, m.seq);
      if (this.gate && !["AFTER_CUTOFF", "SESSION_CLOSED"].includes(m.code)) {
        this.stopMic();
        this.events.stopped();
        this.events.problem(m.code === "TOO_LONG" ? "This visit has reached the 30 minute limit. Finish it now." : "Recording stopped. Press resume to continue.");
      }
    }
  }

  private async resend(): Promise<void> {
    for (const f of await spool.pending(this.session)) {
      await this.send(f, await spool.read(f));
    }
  }

  /** Wait until every captured frame is acknowledged. False if it could not be delivered in time. */
  async flush(timeoutMs = 8000): Promise<boolean> {
    await this.chain;
    const deadline = Date.now() + timeoutMs;
    let nextResend = Date.now() + 2000;
    while (Date.now() < deadline) {
      if ((await spool.pending(this.session)).length === 0) return true;
      if (Date.now() > nextResend) {
        this.connect();
        await this.resend();
        nextResend = Date.now() + 2000;
      }
      await new Promise((r) => setTimeout(r, 150));
    }
    return false;
  }

  dispose(): void {
    this.disposed = true;
    this.stopMic();
    window.clearTimeout(this.retry);
    this.socket?.close();
  }
}

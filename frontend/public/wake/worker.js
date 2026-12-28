// Hears "Hey Scribe" on this device. Sound comes in; when the word is heard, a number goes out: how long ago it began; nothing here can reach the network with sound.
// Just before that, {name}: the sound of "Hey Scribe" alone, for the page to compare the voice (voiceId.ts).
// Engine: sherpa-onnx keyword spotting (Apache-2.0), model zh-en 3M (2025-12-20). See NOTICE.txt.
let kws, open, whole, answer, secret = false; // private mode: whole hears "Hey Scribe, continue"; answer only "continue", after Scribe has asked
self.Module = {
  locateFile: (f) => "/wake/" + f,
  print: () => {}, printErr: () => {},
  onAbort: () => postMessage("failed"),
  onRuntimeInitialized: () => {
    try {
      const make = (keywords) => createKws(self.Module, {
        featConfig: { samplingRate: 16000, featureDim: 80 },
        modelConfig: {
          transducer: { encoder: "./encoder.onnx", decoder: "./decoder.onnx", joiner: "./joiner.onnx" },
          tokens: "./tokens.txt", provider: "cpu", modelType: "", numThreads: 1, debug: 0, modelingUnit: "cjkchar", bpeVocab: "",
        },
        maxActivePaths: 8, numTrailingBlanks: 1, keywordsScore: 2, keywordsThreshold: 0.1, keywords,
      });
      kws = open = make(self.KEYWORDS);
      self.make = make;
      if (secret) prepare();
      postMessage("ready");
    } catch { postMessage("failed"); }
  },
};
// The engine hears the word best when it starts listening just before it. Real rooms give no clean pause to start at, so
// while there is any sound a new listener starts every few tenths of a second, and each lives long enough for one "Hey Scribe".
// Every listener gets the sound brought to the same loudness, so a quiet microphone works too.
const EVERY = 4, LIFE = 26; // tenths of a second
let levels = [], recent = [], since = 99, ears = [], second = 0; // second: tenths of a second left for another listener to agree
let last = []; // the last seconds as they came
/** The engine says when each sound was spoken. The "S" of Scribe is always there; "Hey" may be clipped. */
function cut(ear, r) {
  const ago = 0.8 + (ear.age - 1) * 0.1, s = r.timestamps?.[r.tokens?.indexOf("S")], b = r.timestamps?.at(-1); // a listener starts with 0.4 s of silence and 0.4 s of sound
  if (s === undefined || b === undefined) return postMessage({ name: new Int16Array(0) }); // unknown: the last one must not be judged again
  const all = new Int16Array(last.length * 1600);
  last.forEach((x, i) => all.set(x, i * 1600));
  const at = (t) => Math.max(0, Math.min(all.length, all.length - Math.round((ago - t) * 16000)));
  postMessage({ name: all.slice(at(s - 0.38), at(b + 0.16)) });
}
const drop = () => { ears.forEach((e) => e.stream.free()); ears = []; second = 0; };
// Private mode. Leaving it by mistake would record what must not be recorded, so it takes either the whole phrase in one breath,
// or the name, heard by two listeners, then Scribe's own "Still private. Say continue", and then that word.
const BREATH = 18, ANSWER = 80; // tenths of a second to finish the phrase, and to answer
let left = 0, asked = false, certain = false, voice = 1, late = [], tape = [];
// The answer must stand alone: a short word with quiet before and after it. Ordinary talk is full of sounds that resemble "continue".
const ALONE = 16; // tenths of a second at most
let wordFor = 0, quietFor = 0, alone = false, got = false;
function answered(rms) {
  if (rms > Math.max(0.0008, 0.15 * Math.max(...levels.slice(-30)))) { if (!wordFor) alone = quietFor >= 3; wordFor++; quietFor = 0; return false; }
  if (++quietFor !== 5) return false;
  const yes = got && alone && wordFor <= ALONE;
  wordFor = 0; got = false;
  drop();
  return yes;
}
const prepare = () => { whole ??= self.make(self.CONTINUE); answer ??= self.make(self.ANSWER); };
const quit = () => { late.forEach((e) => e.stream.free()); late = []; left = 0; asked = certain = false; };
const listenFor = (engine) => { drop(); quit(); kws = engine; since = 99; };
const found = (engine, ear) => { while (engine.isReady(ear.stream)) { engine.decode(ear.stream); if (engine.getResult(ear.stream).keyword) return true; } return false; };
function goOn() { listenFor(open); postMessage("continue"); }
function named() { // the name was heard: does the rest of the phrase follow?
  if (left) { certain = true; return; }
  left = BREATH;
  voice = Math.min(40, 0.1 / Math.max(...levels.slice(-20), 1e-4)); // from the whole name: its first instant can be faint, and then the answer would be distorted
  for (const start of [22, 18, 14, 11]) {
    const e = { stream: whole.createStream(), gain: voice };
    e.stream.acceptWaveform(16000, new Float32Array(6400));
    tape.slice(-start).forEach((x) => feed(e, x));
    late.push(e);
  }
}
function feed(ear, x) {
  const y = new Float32Array(x.length);
  for (let i = 0; i < x.length; i++) y[i] = Math.max(-1, Math.min(1, x[i] * ear.gain));
  ear.stream.acceptWaveform(16000, y);
}
self.onmessage = (e) => {
  if (e.data === "private" || e.data === "open") {
    secret = e.data === "private";
    if (!kws) return;
    if (secret) prepare();
    return listenFor(open);
  }
  if (e.data === "ask") { // "Say continue" has been said aloud: now the answer
    if (kws && secret) { listenFor(answer); left = ANSWER; asked = true; wordFor = quietFor = 0; got = alone = false; }
    return;
  }
  if (!kws) return;
  if (e.data === "reset") return drop();
  if (e.data === "ping") return postMessage("pong"); // for measuring how far behind it is
  if (left && !--left) { const ask = certain && !asked; listenFor(open); if (ask) postMessage("name"); } // only the name: Scribe says how to go on
  const pcm = new Int16Array(e.data), x = new Float32Array(pcm.length);
  let sum = 0;
  for (let i = 0; i < pcm.length; i++) { x[i] = pcm[i] / 32768; sum += x[i] * x[i]; }
  const rms = Math.sqrt(sum / x.length);
  last = [...last.slice(-29), pcm];
  levels = [...levels.slice(-59), rms];
  recent = [...recent.slice(-3), x];
  tape = secret ? [...tape.slice(-24), x] : [];
  for (const e of late) { feed(e, x); if (found(whole, e)) return goOn(); }
  since++;
  const heard = levels.filter((v) => v > 1e-5).sort((a, b) => a - b);
  const room = heard.length > 10 ? heard[Math.floor(heard.length * 0.2)] : 0;
  ears.forEach((ear) => feed(ear, x));
  if (rms > (asked ? 0.0008 : Math.max(0.0008, 1.5 * room)) && since >= (asked ? 2 : EVERY) && !second) {
    const ear = { stream: kws.createStream(), age: 0, gain: asked ? voice : Math.min(40, 0.1 / Math.max(...levels.slice(-15), 1e-4)) };
    ear.stream.acceptWaveform(16000, new Float32Array(6400));
    recent.forEach((r) => feed(ear, r));
    ears.push(ear);
    since = 0;
  }
  ears = ears.filter((ear) => ++ear.age <= LIFE || (ear.stream.free(), false));
  for (const ear of [...ears]) {
    while (kws.isReady(ear.stream)) {
      kws.decode(ear.stream);
      const result = kws.getResult(ear.stream);
      if (!result.keyword) continue;
      since = 0;
      if (!asked && !second && !left) cut(ear, result);
      if (asked) { got = true; ears = ears.filter((x) => x !== ear); ear.stream.free(); break; }
      if (secret) { named(); ears = ears.filter((x) => x !== ear); ear.stream.free(); break; }
      if (second) { postMessage("sure"); return drop(); } // two listeners that began at different moments heard it
      postMessage(ear.age);
      second = 4;
      ears = ears.filter((x) => x !== ear);
      ear.stream.free();
      break;
    }
  }
  if (second && !--second) drop();
  if (asked && answered(rms)) goOn();
};
importScripts("/wake/keywords.js", "/wake/sherpa-onnx-kws.js", "/wake/sherpa-onnx-wasm-kws-main.js");

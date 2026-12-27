// Hears "Hey Scribe" on this device. Sound comes in; when the word is heard, a number goes out: how long ago it began; nothing here can reach the network with sound.
// Engine: sherpa-onnx keyword spotting (Apache-2.0), model zh-en 3M (2025-12-20). See NOTICE.txt.
let kws, open, closed, secret = false; // closed: hears only "Hey Scribe, continue"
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
      if (secret) { closed = make(self.CONTINUE); kws = closed; }
      self.make = make;
      postMessage("ready");
    } catch { postMessage("failed"); }
  },
};
// The engine hears the word best when it starts listening just before it. Real rooms give no clean pause to start at, so
// while there is any sound a new listener starts every few tenths of a second, and each lives long enough for one "Hey Scribe".
// Every listener gets the sound brought to the same loudness, so a quiet microphone works too.
const EVERY = 4, LIFE = 26; // tenths of a second
let levels = [], recent = [], since = 99, ears = [], second = 0; // second: tenths of a second left for another listener to agree
const drop = () => { ears.forEach((e) => e.stream.free()); ears = []; second = 0; };
function feed(ear, x) {
  const y = new Float32Array(x.length);
  for (let i = 0; i < x.length; i++) y[i] = Math.max(-1, Math.min(1, x[i] * ear.gain));
  ear.stream.acceptWaveform(16000, y);
}
self.onmessage = (e) => {
  if (e.data === "private" || e.data === "open") {
    secret = e.data === "private";
    if (!kws) return;
    drop();
    if (secret) closed ??= self.make(self.CONTINUE);
    kws = secret ? closed : open;
    return;
  }
  if (!kws) return;
  if (e.data === "reset") return drop();
  if (e.data === "ping") return postMessage("pong"); // for measuring how far behind it is
  const pcm = new Int16Array(e.data), x = new Float32Array(pcm.length);
  let sum = 0;
  for (let i = 0; i < pcm.length; i++) { x[i] = pcm[i] / 32768; sum += x[i] * x[i]; }
  const rms = Math.sqrt(sum / x.length);
  levels = [...levels.slice(-59), rms];
  recent = [...recent.slice(-3), x];
  since++;
  const heard = levels.filter((v) => v > 1e-5).sort((a, b) => a - b);
  const room = heard.length > 10 ? heard[Math.floor(heard.length * 0.2)] : 0;
  ears.forEach((ear) => feed(ear, x));
  if (rms > Math.max(0.0008, 1.5 * room) && since >= EVERY && !second) {
    const ear = { stream: kws.createStream(), age: 0, gain: Math.min(40, 0.1 / Math.max(...levels.slice(-15), 1e-4)) };
    ear.stream.acceptWaveform(16000, new Float32Array(6400));
    recent.forEach((r) => feed(ear, r));
    ears.push(ear);
    since = 0;
  }
  ears = ears.filter((ear) => ++ear.age <= (secret ? 42 : LIFE) || (ear.stream.free(), false));
  for (const ear of [...ears]) {
    while (kws.isReady(ear.stream)) {
      kws.decode(ear.stream);
      if (!kws.getResult(ear.stream).keyword) continue;
      since = 0;
      if (secret) { postMessage("continue"); return drop(); }
      if (second) { postMessage("sure"); return drop(); } // two listeners that began at different moments heard it
      postMessage(ear.age);
      second = 4;
      ears = ears.filter((x) => x !== ear);
      ear.stream.free();
      break;
    }
  }
  if (second && !--second) drop();
};
importScripts("/wake/keywords.js", "/wake/sherpa-onnx-kws.js", "/wake/sherpa-onnx-wasm-kws-main.js");

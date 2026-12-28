// Turns a stretch of speech into 192 numbers that say how the voice sounds, not what was said. Runs on this device; nothing is sent.
// In: {id, pcm} with 16 kHz samples. Out: {id, v}, or {id} if it could not be done. "ready" or "failed" once at the start.
importScripts("/voice-id/ort.wasm.min.js");
const SIZE = 512, WINDOW = 400, STEP = 160, BANDS = 80;
const mel = (f) => 1127 * Math.log(1 + f / 700);
// The filter bank the model was trained with (Kaldi: 25 ms every 10 ms, 80 bands from 20 to 7600 Hz). Checked against the reference: same result.
const bank = (() => {
  const low = mel(20), d = (mel(7600) - low) / (BANDS + 1);
  return Array.from({ length: BANDS }, (_, b) => {
    const l = low + b * d, c = l + d, r = c + d, w = [];
    for (let i = 0; i < SIZE / 2; i++) { const m = mel(i * 16000 / SIZE); if (m > l && m < r) w.push([i, m <= c ? (m - l) / d : (r - m) / d]); }
    return w;
  });
})();
const shape = Float64Array.from({ length: WINDOW }, (_, i) => Math.pow(0.5 - 0.5 * Math.cos(2 * Math.PI * i / (WINDOW - 1)), 0.85));
function fft(re, im) {
  for (let i = 1, j = 0; i < SIZE; i++) {
    let b = SIZE >> 1;
    for (; j & b; b >>= 1) j ^= b;
    j ^= b;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let n = 2; n <= SIZE; n <<= 1) for (let k = 0; k < n / 2; k++) {
    const c = Math.cos(-2 * Math.PI * k / n), s = Math.sin(-2 * Math.PI * k / n);
    for (let p = k; p < SIZE; p += n) {
      const q = p + n / 2, x = re[q] * c - im[q] * s, y = re[q] * s + im[q] * c;
      re[q] = re[p] - x; im[q] = im[p] - y; re[p] += x; im[p] += y;
    }
  }
}
function features(x) {
  const T = Math.floor((x.length + STEP / 2) / STEP), out = new Float32Array(T * BANDS);
  for (let t = 0; t < T; t++) {
    const f = new Float64Array(SIZE), im = new Float64Array(SIZE), at = t * STEP + STEP / 2 - WINDOW / 2;
    let mean = 0;
    for (let i = 0; i < WINDOW; i++) {
      let k = at + i;
      while (k < 0 || k >= x.length) k = k < 0 ? -k - 1 : 2 * x.length - 1 - k;
      f[i] = x[k]; mean += x[k] / WINDOW;
    }
    for (let i = 0; i < WINDOW; i++) f[i] -= mean;
    for (let i = WINDOW - 1; i > 0; i--) f[i] -= 0.97 * f[i - 1];
    f[0] *= 0.03;
    for (let i = 0; i < WINDOW; i++) f[i] *= shape[i];
    fft(f, im);
    for (let b = 0; b < BANDS; b++) {
      let e = 0;
      for (const [i, w] of bank[b]) e += w * (f[i] * f[i] + im[i] * im[i]);
      out[t * BANDS + b] = Math.log(Math.max(e, 1.1920929e-7));
    }
  }
  for (let b = 0; b < BANDS; b++) { // each band around its own average: a microphone's colour matters less
    let mean = 0;
    for (let t = 0; t < T; t++) mean += out[t * BANDS + b] / T;
    for (let t = 0; t < T; t++) out[t * BANDS + b] -= mean;
  }
  return [out, T];
}
let net;
async function voice(pcm) {
  let top = 1;
  for (const s of pcm) top = Math.max(top, Math.abs(s));
  const [f, T] = features(Float32Array.from(pcm, (s) => 0.5 * s / top)); // the same loudness for everybody
  const v = (await net.run({ x: new ort.Tensor("float32", f, [1, T, BANDS]) })).embedding.data, n = Math.hypot(...v);
  return Float32Array.from(v, (y) => y / n);
}
let line = Promise.resolve();
onmessage = ({ data: { id, pcm } }) => {
  line = line.then(async () => { try { postMessage({ id, v: await voice(pcm) }); } catch { postMessage({ id }); } });
};
ort.env.wasm.numThreads = 1;
ort.env.wasm.wasmPaths = "/voice-id/";
line = ort.InferenceSession.create("/voice-id/campplus.onnx", { executionProviders: ["wasm"] }).then((s) => { net = s; postMessage("ready"); }, () => postMessage("failed"));

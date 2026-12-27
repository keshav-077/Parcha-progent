// Soft tones, so the doctor knows listening stopped without looking at the screen.
function tone(notes: number[]) {
  try {
    const context = new AudioContext();
    notes.forEach((hz, i) => {
      const at = context.currentTime + i * 0.16;
      const osc = context.createOscillator(), gain = context.createGain();
      osc.frequency.value = hz;
      gain.gain.setValueAtTime(0, at);
      gain.gain.linearRampToValueAtTime(0.12, at + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, at + 0.3);
      osc.connect(gain).connect(context.destination);
      osc.start(at);
      osc.stop(at + 0.32);
    });
    window.setTimeout(() => void context.close(), 1000);
  } catch { /* no sound: the dark screen still shows it */ }
}
export const chime = () => tone([660, 440]);
/** "Hey Scribe" was heard: go on. */
export const yes = () => tone([520, 780]);

/** Listening to the visit now. */
export const ready = () => tone([780]);

/** One reminder that listening is still off, in case the doctor went back to the visit. */
export function remind(seconds: number): () => void {
  const t = window.setTimeout(() => tone([520]), seconds * 1000);
  return () => window.clearTimeout(t);
}

// Downsamples the microphone to 16 kHz mono PCM16 and emits 100 ms frames.
// When the gate closes, buffered audio is discarded, never flushed.
class Capture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.open = true;
    this.frame = new Int16Array(1600);
    this.filled = 0;
    this.sum = 0;
    this.count = 0;
    this.phase = 0;
    this.port.onmessage = (e) => {
      if (e.data === "close") {
        this.open = false;
        this.filled = 0;
      }
    };
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!this.open) return false;
    if (!channel) return true;
    for (let i = 0; i < channel.length; i++) {
      this.sum += channel[i];
      this.count++;
      this.phase += 1;
      while (this.phase >= this.ratio) {
        this.phase -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.count ? this.sum / this.count : channel[i]));
        this.sum = 0;
        this.count = 0;
        this.frame[this.filled++] = Math.round(v * 32767);
        if (this.filled === 1600) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(1600);
          this.filled = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("capture", Capture);

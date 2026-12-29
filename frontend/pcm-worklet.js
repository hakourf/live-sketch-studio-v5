/**
 * Dedicated Real-Time AudioWorklet Processor for uninterrupted 16kHz PCM16 mic streaming.
 * Runs on Chrome's real-time audio rendering thread — completely isolated from Canvas2D animation & DOM updates!
 */

const TARGET_SR = 16000;
const CHUNK_SAMPLES = 640; // 40ms @ 16kHz (4 x 40ms = 160ms Nemotron encoder step)

class Pcm16StreamerProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._ratio = sampleRate / TARGET_SR;
    this._phase = 0;
    this._accum = 0;
    this._accumCount = 0;
    this._out = new Int16Array(CHUNK_SAMPLES);
    this._outIdx = 0;
    this._rmsSum = 0;
    this._rmsCount = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input.length) return true;
    const ch0 = input[0];
    if (!ch0 || !ch0.length) return true;

    for (let i = 0; i < ch0.length; i++) {
      const s = ch0[i];
      this._rmsSum += s * s;
      this._rmsCount++;

      // Box-filter downsampling from hardware sampleRate (e.g. 48kHz / 44.1kHz) to exact 16kHz
      this._accum += s;
      this._accumCount++;
      this._phase += 1;

      if (this._phase >= this._ratio) {
        this._phase -= this._ratio;
        const avg = this._accumCount > 0 ? this._accum / this._accumCount : s;
        this._accum = 0;
        this._accumCount = 0;

        const clamped = avg < -1 ? -1 : avg > 1 ? 1 : avg;
        this._out[this._outIdx++] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;

        if (this._outIdx >= CHUNK_SAMPLES) {
          const rms = Math.min(1, Math.sqrt(this._rmsSum / Math.max(1, this._rmsCount)) * 5.2);
          this._rmsSum = 0;
          this._rmsCount = 0;

          const transfer = this._out.buffer;
          this.port.postMessage({ pcm: transfer, rms }, [transfer]);
          this._out = new Int16Array(CHUNK_SAMPLES);
          this._outIdx = 0;
        }
      }
    }

    return true;
  }
}

registerProcessor("pcm16-streamer", Pcm16StreamerProcessor);

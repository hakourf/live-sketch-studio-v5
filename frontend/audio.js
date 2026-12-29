/**
 * Uninterrupted 16kHz mono PCM16 browser microphone streamer for Nemotron 3.5 WebSocket STT.
 * Uses dedicated-thread AudioWorkletNode (zero frame drops during heavy canvas drawing),
 * with automatic fallback to ScriptProcessor only if AudioWorklet is unavailable.
 */

(function () {
  const TARGET_SR = 16000;
  const CHUNK_SAMPLES = 640; // 40ms low-latency chunks

  function downsampleFloat32(input, inRate, outRate) {
    if (inRate === outRate) return input;
    const ratio = inRate / outRate;
    const outLen = Math.floor(input.length / ratio);
    const out = new Float32Array(outLen);
    let offsetResult = 0;
    let offsetBuffer = 0;
    while (offsetResult < outLen) {
      const nextOffset = Math.round((offsetResult + 1) * ratio);
      let accum = 0;
      let count = 0;
      for (let i = offsetBuffer; i < nextOffset && i < input.length; i++) {
        accum += input[i];
        count++;
      }
      out[offsetResult] = count > 0 ? accum / count : 0;
      offsetResult++;
      offsetBuffer = nextOffset;
    }
    return out;
  }

  function floatToInt16PCM(float32) {
    const buf = new ArrayBuffer(float32.length * 2);
    const view = new DataView(buf);
    for (let i = 0; i < float32.length; i++) {
      const s = Math.max(-1, Math.min(1, float32[i]));
      view.setInt16(i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return buf;
  }

  class MicStreamer {
    constructor({ onChunk, onVolume, onError }) {
      this.onChunk = onChunk;
      this.onVolume = onVolume;
      this.onError = onError;
      this.active = false;
      this.mode = "idle";
      this._stream = null;
      this._ctx = null;
      this._source = null;
      this._worklet = null;
      this._processor = null;
      this._muteGain = null;
      this._pending = [];
      this._pendingLen = 0;
    }

    async start() {
      if (this.active) return;
      try {
        this._stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        this._ctx = new AudioCtx({ latencyHint: "interactive" });
        if (this._ctx.state === "suspended") {
          await this._ctx.resume();
        }
        this._source = this._ctx.createMediaStreamSource(this._stream);

        // Prefer dedicated-thread AudioWorklet so canvas rendering never drops mic frames!
        if (this._ctx.audioWorklet && typeof AudioWorkletNode !== "undefined") {
          try {
            const ver = encodeURIComponent(window.CLIENT_VERSION || Date.now());
            await this._ctx.audioWorklet.addModule(`/static/pcm-worklet.js?v=${ver}`);
            this._worklet = new AudioWorkletNode(this._ctx, "pcm16-streamer", {
              numberOfInputs: 1,
              numberOfOutputs: 1,
              channelCount: 1,
            });
            this._worklet.port.onmessage = (ev) => {
              if (!this.active) return;
              const { pcm, rms } = ev.data || {};
              if (typeof rms === "number") this.onVolume?.(rms);
              if (pcm) this.onChunk?.(pcm);
            };
            this._source.connect(this._worklet);
            this._muteGain = this._ctx.createGain();
            this._muteGain.gain.value = 0;
            this._worklet.connect(this._muteGain);
            this._muteGain.connect(this._ctx.destination);
            this.mode = "worklet";
            this.active = true;
            return;
          } catch (workletErr) {
            console.warn("AudioWorklet unavailable, falling back to ScriptProcessor:", workletErr);
          }
        }

        // Fallback: ScriptProcessor
        const inRate = this._ctx.sampleRate;
        this._processor = this._ctx.createScriptProcessor(1024, 1, 1);
        this._processor.onaudioprocess = (ev) => {
          if (!this.active) return;
          const ch0 = ev.inputBuffer.getChannelData(0);
          let sum = 0;
          for (let i = 0; i < ch0.length; i++) sum += ch0[i] * ch0[i];
          const rms = Math.min(1, Math.sqrt(sum / ch0.length) * 5.2);
          this.onVolume?.(rms);

          const ds = downsampleFloat32(ch0, inRate, TARGET_SR);
          this._pending.push(ds);
          this._pendingLen += ds.length;

          while (this._pendingLen >= CHUNK_SAMPLES) {
            const merged = new Float32Array(CHUNK_SAMPLES);
            let filled = 0;
            while (filled < CHUNK_SAMPLES && this._pending.length) {
              const head = this._pending[0];
              const need = CHUNK_SAMPLES - filled;
              if (head.length <= need) {
                merged.set(head, filled);
                filled += head.length;
                this._pending.shift();
              } else {
                merged.set(head.subarray(0, need), filled);
                this._pending[0] = head.subarray(need);
                filled += need;
              }
            }
            this._pendingLen -= CHUNK_SAMPLES;
            this.onChunk?.(floatToInt16PCM(merged));
          }
        };

        this._source.connect(this._processor);
        this._muteGain = this._ctx.createGain();
        this._muteGain.gain.value = 0;
        this._processor.connect(this._muteGain);
        this._muteGain.connect(this._ctx.destination);
        this.mode = "script";
        this.active = true;
      } catch (err) {
        this.stop();
        this.onError?.(err);
        throw err;
      }
    }

    stop() {
      this.active = false;
      this.mode = "idle";
      this._pending = [];
      this._pendingLen = 0;
      if (this._worklet) {
        this._worklet.port.onmessage = null;
        this._worklet.disconnect();
        this._worklet = null;
      }
      if (this._processor) {
        this._processor.disconnect();
        this._processor.onaudioprocess = null;
        this._processor = null;
      }
      if (this._source) {
        this._source.disconnect();
        this._source = null;
      }
      if (this._muteGain) {
        this._muteGain.disconnect();
        this._muteGain = null;
      }
      if (this._ctx) {
        this._ctx.close().catch(() => {});
        this._ctx = null;
      }
      if (this._stream) {
        this._stream.getTracks().forEach((t) => t.stop());
        this._stream = null;
      }
      this.onVolume?.(0);
    }
  }

  window.MicStreamer = MicStreamer;
})();

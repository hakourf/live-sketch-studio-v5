"""Real-time continuous Korean/Multilingual ASR powered by NVIDIA Nemotron 3.5 + sherpa-onnx.

Designed for uninterrupted continuous speech while downstream LLM drawing runs concurrently:
  - Dedicated stream reset via `rec.reset(stream)` (no cold stream reallocation)
  - No destructive mid-speech `rule3` forced resets
  - Adaptive noise-floor RMS tracking so quiet voices aren't prematurely cut and noisy rooms still commit
  - Exact raw-text cursor tracking for rolling sentence emission without stripping drift
  - Short pre-roll ring buffer to avoid clipping the onset of the next sentence after silence resets
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import numpy as np
import sherpa_onnx
import soundfile as sf

logger = logging.getLogger("live_sketch.stt")


@dataclass
class STTEvent:
    kind: str  # "partial" | "final" | "status" | "error"
    text: str = ""
    full_buffer: str = ""
    reason: str = ""
    latency_ms: float = 0.0


class NemotronStreamingEngine:
    """Thread-safe wrapper around sherpa-onnx OnlineRecognizer for Nemotron 3.5 ASR."""

    def __init__(
        self,
        model_dir: Path,
        language: str = "ko",
        num_threads: int = 4,
        provider: str = "cpu",
        chunk_ms: int = 160,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.language = language
        self.num_threads = num_threads
        self.provider = provider
        self.chunk_ms = chunk_ms
        self._recognizer: Optional[sherpa_onnx.OnlineRecognizer] = None
        self._load_lock = threading.Lock()
        self.load_time_sec: float = 0.0

    def switch_model(self, model_dir: Path, chunk_ms: int) -> None:
        with self._load_lock:
            self.model_dir = Path(model_dir)
            self.chunk_ms = chunk_ms
            self._recognizer = None
        self.ensure_loaded()

    @property
    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def ensure_loaded(self) -> sherpa_onnx.OnlineRecognizer:
        if self._recognizer is not None:
            return self._recognizer
        with self._load_lock:
            if self._recognizer is not None:
                return self._recognizer
            encoder = self.model_dir / "encoder.int8.onnx"
            decoder = self.model_dir / "decoder.int8.onnx"
            joiner = self.model_dir / "joiner.int8.onnx"
            tokens = self.model_dir / "tokens.txt"
            missing = [p.name for p in (encoder, decoder, joiner, tokens) if not p.exists()]
            if missing:
                raise FileNotFoundError(
                    f"Nemotron model files missing in {self.model_dir}: {', '.join(missing)}"
                )

            t0 = time.perf_counter()
            logger.info("Loading Nemotron 3.5 (%dms) streaming ASR from %s ...", self.chunk_ms, self.model_dir)
            self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                tokens=str(tokens),
                encoder=str(encoder),
                decoder=str(decoder),
                joiner=str(joiner),
                model_type="nemotron",
                num_threads=self.num_threads,
                provider=self.provider,
                sample_rate=16000,
                feature_dim=128,
                decoding_method="greedy_search",
                enable_endpoint_detection=True,
                # Rule 1: long silence when nothing decoded yet
                rule1_min_trailing_silence=2.2,
                # Rule 2: v5 standard pause after decoded speech
                rule2_min_trailing_silence=1.1,
                # Rule 3: v5 standard utterance boundary
                rule3_min_utterance_length=16.0,
            )
            self.load_time_sec = round(time.perf_counter() - t0, 2)
            logger.info("Nemotron 3.5 (%dms) loaded in %.2fs", self.chunk_ms, self.load_time_sec)
            return self._recognizer

    def create_session(
        self,
        language: Optional[str] = None,
        silence_commit_sec: float = 1.25,
        rolling_char_limit: int = 52,
    ) -> "NemotronStreamSession":
        rec = self.ensure_loaded()
        return NemotronStreamSession(
            recognizer=rec,
            language=language or self.language,
            silence_commit_sec=silence_commit_sec,
            rolling_char_limit=rolling_char_limit,
            tail_pad_sec=0.24 if self.chunk_ms <= 160 else 0.56,
        )

    def transcribe_file_streaming(
        self,
        audio_path: Path,
        language: Optional[str] = None,
        on_partial: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """Run realistic chunked streaming transcription on a WAV/audio file."""
        rec = self.ensure_loaded()
        samples, sr = sf.read(str(audio_path), dtype="float32")
        if samples.ndim > 1:
            samples = samples[:, 0]

        stream = rec.create_stream()
        lang = language or self.language
        if hasattr(stream, "set_option") and lang:
            stream.set_option("language", lang)

        t0 = time.perf_counter()
        chunk_size = int((0.04 if self.chunk_ms <= 160 else 0.16) * sr)
        last_txt = ""
        segments: List[str] = []
        partials: List[str] = []

        for i in range(0, len(samples), chunk_size):
            chunk = samples[i : i + chunk_size]
            stream.accept_waveform(sr, chunk)
            while rec.is_ready(stream):
                rec.decode_stream(stream)
            txt = rec.get_result(stream).strip()
            if txt and txt != last_txt:
                last_txt = txt
                partials.append(txt)
                if on_partial:
                    on_partial(txt)
            if rec.is_endpoint(stream):
                if txt:
                    segments.append(txt)
                rec.reset(stream)
                if hasattr(stream, "set_option") and lang:
                    stream.set_option("language", lang)
                last_txt = ""

        # Flush remaining audio
        tail = np.zeros(int(0.40 * sr), dtype=np.float32)
        stream.accept_waveform(sr, tail)
        stream.input_finished()
        while rec.is_ready(stream):
            rec.decode_stream(stream)
        rem = rec.get_result(stream).strip()
        if rem:
            segments.append(rem)

        elapsed = time.perf_counter() - t0
        audio_sec = len(samples) / float(sr)
        full_text = " ".join(segments).strip()
        return {
            "text": full_text,
            "segments": segments,
            "partials_count": len(partials),
            "audio_sec": round(audio_sec, 2),
            "infer_sec": round(elapsed, 2),
            "rtf": round(elapsed / max(audio_sec, 0.01), 3),
            "language": lang,
        }


class NemotronStreamSession:
    """Continuous stateful mic streaming session that never drops speech across sentence boundaries."""

    def __init__(
        self,
        recognizer: sherpa_onnx.OnlineRecognizer,
        language: str = "ko",
        silence_commit_sec: float = 0.58,
        rolling_char_limit: int = 26,
        tail_pad_sec: float = 0.20,
    ) -> None:
        self._rec = recognizer
        self._lock = threading.Lock()
        self.language = language
        self.silence_commit_sec = silence_commit_sec
        self.rolling_char_limit = rolling_char_limit
        self.tail_pad_sec = tail_pad_sec
        self._stream = self._make_stream()
        self._last_raw = ""
        self._emitted_raw_idx = 0
        self._last_change_ts = time.perf_counter()
        self._last_speech_ts = time.perf_counter()
        # Adaptive noise floor so quiet mics still detect speech and noisy rooms still detect silence
        self._noise_floor = 0.004
        # Keep ~200ms (5 x 40ms) of recent audio to replay if user starts speaking right across a reset
        self._preroll: Deque[np.ndarray] = deque(maxlen=5)

    def _make_stream(self) -> Any:
        s = self._rec.create_stream()
        if hasattr(s, "set_option") and self.language:
            s.set_option("language", self.language)
        return s

    def set_language(self, language: str) -> None:
        with self._lock:
            self.language = language
            self._hard_reset_locked()

    def _hard_reset_locked(self) -> None:
        self._stream = self._make_stream()
        self._last_raw = ""
        self._emitted_raw_idx = 0
        self._preroll.clear()
        now = time.perf_counter()
        self._last_change_ts = now
        self._last_speech_ts = now

    def _soft_reset_locked(self, replay_preroll: bool = False) -> None:
        """Reset decoder state cleanly via rec.reset(stream) and optionally replay tiny onset pre-roll."""
        try:
            self._rec.reset(self._stream)
            if hasattr(self._stream, "set_option") and self.language:
                self._stream.set_option("language", self.language)
        except Exception:
            self._stream = self._make_stream()
        self._last_raw = ""
        self._emitted_raw_idx = 0
        now = time.perf_counter()
        self._last_change_ts = now

        if replay_preroll and self._preroll:
            # Replay last ~120ms if user was already starting the next syllable
            tail_chunks = list(self._preroll)[-3:]
            merged = np.concatenate(tail_chunks)
            if merged.size > 0:
                self._stream.accept_waveform(16000, merged)
                while self._rec.is_ready(self._stream):
                    self._rec.decode_stream(self._stream)
                self._last_raw = self._rec.get_result(self._stream)

    def reset(self) -> None:
        with self._lock:
            self._hard_reset_locked()

    def accept_pcm16(self, pcm_bytes: bytes, sample_rate: int = 16000) -> List[STTEvent]:
        """Accept raw 16-bit signed little-endian PCM mono audio and return STT events."""
        if not pcm_bytes:
            return []
        samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        return self.accept_float32(samples, sample_rate=sample_rate)

    def _get_uncommitted_raw_slice(self, raw_text: str) -> Tuple[int, str]:
        """Return (effective_start_idx, stripped_uncommitted_text) safely handling minor revisions."""
        start = min(self._emitted_raw_idx, len(raw_text))
        tail = raw_text[start:]
        stripped = tail.strip()
        return start, stripped

    def accept_float32(self, samples: np.ndarray, sample_rate: int = 16000) -> List[STTEvent]:
        if samples.size == 0:
            return []
        t0 = time.perf_counter()
        events: List[STTEvent] = []
        rms = float(np.sqrt(np.mean(samples * samples)))
        now = time.perf_counter()

        with self._lock:
            self._preroll.append(samples)

            # Adaptive noise-floor tracker: slowly tracks quiet baseline, reacts instantly to speech
            speech_thresh = max(0.006, min(0.035, self._noise_floor * 2.6 + 0.003))
            is_voiced = rms > speech_thresh
            if is_voiced:
                self._last_speech_ts = now
            else:
                self._noise_floor = self._noise_floor * 0.96 + rms * 0.04

            self._stream.accept_waveform(sample_rate, samples)
            while self._rec.is_ready(self._stream):
                self._rec.decode_stream(self._stream)

            raw_text = self._rec.get_result(self._stream)
            is_ep = self._rec.is_endpoint(self._stream)

            if raw_text != self._last_raw:
                self._last_raw = raw_text
                self._last_change_ts = now
                _, uncommitted = self._get_uncommitted_raw_slice(raw_text)
                if uncommitted:
                    events.append(
                        STTEvent(
                            kind="partial",
                            text=uncommitted,
                            full_buffer=raw_text.strip(),
                            latency_ms=round((time.perf_counter() - t0) * 1000, 1),
                        )
                    )

            start_idx, uncommitted = self._get_uncommitted_raw_slice(self._last_raw)

            # Trigger 1: Sherpa endpoint detected (natural pause after speech)
            # Only reset if not actively voicing right on this frame, OR replay tiny pre-roll if speech just resumed
            if is_ep:
                if uncommitted:
                    events.append(
                        STTEvent(
                            kind="final",
                            text=uncommitted,
                            full_buffer=self._last_raw.strip(),
                            reason="endpoint",
                        )
                    )
                self._soft_reset_locked(replay_preroll=is_voiced)
                if self._last_raw.strip():
                    events.append(
                        STTEvent(
                            kind="partial",
                            text=self._last_raw.strip(),
                            full_buffer=self._last_raw.strip(),
                        )
                    )
                return events

            # Trigger 2: Trailing silence after speech clearly paused (never while actively speaking!)
            if (
                uncommitted
                and len(uncommitted) >= 3
                and not is_voiced
                and (now - self._last_change_ts) >= self.silence_commit_sec
                and (now - self._last_speech_ts) >= (self.silence_commit_sec * 0.65)
            ):
                events.append(
                    STTEvent(
                        kind="final",
                        text=uncommitted,
                        full_buffer=self._last_raw.strip(),
                        reason="silence",
                    )
                )
                self._soft_reset_locked(replay_preroll=False)
                return events

            # Trigger 3: Continuous monologue rolling emit — NEVER resets the encoder cache!
            # Emits completed clauses immediately while Nemotron keeps streaming seamlessly.
            raw_tail = self._last_raw[start_idx:]
            if len(uncommitted) >= self.rolling_char_limit:
                cut_in_tail = -1
                min_cut = int(len(raw_tail) * 0.38)
                # First prefer sentence-ending punctuation or natural Korean clause endings
                for sep in (". ", "? ", "! ", "다. ", "요. ", "죠. ", "다 ", "요 ", "죠 ", "고 ", "는데 ", ", "):
                    pos = raw_tail.rfind(sep)
                    if pos >= min_cut:
                        cut_in_tail = pos + len(sep)
                        break
                if cut_in_tail == -1 and len(uncommitted) >= int(self.rolling_char_limit * 1.4):
                    sp = raw_tail.rfind(" ")
                    if sp >= int(len(raw_tail) * 0.50):
                        cut_in_tail = sp + 1

                if cut_in_tail > 0:
                    emit_chunk = raw_tail[:cut_in_tail].strip()
                    if emit_chunk:
                        # Advance exact raw index (no strip offset drift!)
                        self._emitted_raw_idx = start_idx + cut_in_tail
                        events.append(
                            STTEvent(
                                kind="final",
                                text=emit_chunk,
                                full_buffer=self._last_raw.strip(),
                                reason="rolling",
                            )
                        )
                        _, remaining = self._get_uncommitted_raw_slice(self._last_raw)
                        events.append(
                            STTEvent(
                                kind="partial",
                                text=remaining,
                                full_buffer=self._last_raw.strip(),
                            )
                        )

                        # Periodically compact very long continuous streams ONLY if buffer grows huge (> 380 chars)
                        if len(self._last_raw) > 380 and not remaining:
                            self._soft_reset_locked(replay_preroll=is_voiced)

        return events

    def flush(self) -> Optional[STTEvent]:
        """Force-emit any pending recognized text immediately without losing stream health."""
        with self._lock:
            tail = np.zeros(int(self.tail_pad_sec * 16000), dtype=np.float32)
            self._stream.accept_waveform(16000, tail)
            while self._rec.is_ready(self._stream):
                self._rec.decode_stream(self._stream)
            raw_text = self._rec.get_result(self._stream)
            _, uncommitted = self._get_uncommitted_raw_slice(raw_text)
            self._soft_reset_locked(replay_preroll=False)
            if uncommitted:
                return STTEvent(kind="final", text=uncommitted, full_buffer=raw_text.strip(), reason="manual_flush")
            return None


def list_local_audio_devices() -> List[Dict[str, Any]]:
    """List local microphone input devices via sounddevice."""
    try:
        import sounddevice as sd

        devices = sd.query_devices()
        default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else sd.default.device
        out = []
        for idx, dev in enumerate(devices):
            if dev.get("max_input_channels", 0) > 0:
                out.append(
                    {
                        "id": idx,
                        "name": dev["name"],
                        "channels": int(dev["max_input_channels"]),
                        "sample_rate": int(dev["default_samplerate"]),
                        "is_default": idx == default_in,
                    }
                )
        return out
    except Exception as exc:
        logger.warning("Failed to list local audio devices: %s", exc)
        return []


class LocalMicCapture:
    """Optional server-side sounddevice microphone capture that pushes PCM16 into a non-blocking callback."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        on_audio: Callable[[bytes], None],
        device_id: Optional[int] = None,
        sample_rate: int = 16000,
    ) -> None:
        self._loop = loop
        self._on_audio = on_audio
        self._device_id = device_id
        self._sample_rate = sample_rate
        self._stream: Any = None

    def start(self) -> None:
        import sounddevice as sd

        def _cb(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            pcm = (np.clip(indata[:, 0], -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
            self._loop.call_soon_threadsafe(self._on_audio, pcm)

        self._stream = sd.InputStream(
            device=self._device_id,
            samplerate=self._sample_rate,
            channels=1,
            dtype="float32",
            blocksize=int(self._sample_rate * 0.04),
            callback=_cb,
        )
        self._stream.start()

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

"""Studio-grade microphone capture, adaptive denoising, local faster-whisper STT, and auto-correction."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import io
import math
import os
import threading
import time
from typing import Callable, Optional
import wave

import numpy as np

import voice_corrector
import win32_input


@dataclass
class VoiceResult:
    raw_text: str
    corrected_text: str
    engine: str
    modified: bool
    elapsed_ms: int = 0


def list_input_devices() -> list[str]:
    """Return deduplicated list of available physical/virtual microphone names."""
    try:
        import sounddevice as sd
    except Exception:
        return []
    seen: set[str] = set()
    result: list[str] = []
    skip_words = ("переназначение", "первичный драйвер", "stereo mixer", "стерео микшер", "wave")
    for dev in sd.query_devices():
        if dev.get("max_input_channels", 0) <= 0:
            continue
        name = str(dev.get("name", "")).strip()
        if not name:
            continue
        low = name.lower()
        if any(s in low for s in skip_words):
            continue
        if low in seen:
            continue
        seen.add(low)
        result.append(name)
    return result


def resolve_input_device(name_substr: str) -> tuple[Optional[int], int]:
    """Resolve input device index and its native sample rate."""
    import sounddevice as sd

    needle = (name_substr or "").strip().lower()
    if needle:
        for i, dev in enumerate(sd.query_devices()):
            if dev.get("max_input_channels", 0) > 0 and needle in str(dev.get("name", "")).lower():
                sr = int(round(dev.get("default_samplerate", 16000) or 16000))
                return i, max(16000, sr)
    try:
        default_in = sd.default.device[0]
        if default_in is not None and default_in >= 0:
            dev = sd.query_devices(default_in)
            sr = int(round(dev.get("default_samplerate", 16000) or 16000))
            return int(default_in), max(16000, sr)
    except Exception:
        pass
    return None, 16000


def resample_to_16k(audio: np.ndarray, orig_sr: int) -> np.ndarray:
    """Resample float32 mono array from orig_sr to 16000 Hz cleanly."""
    if orig_sr == 16000 or audio.size == 0:
        return audio.astype(np.float32, copy=False)
    try:
        from scipy.signal import resample_poly

        g = math.gcd(16000, int(orig_sr))
        up = 16000 // g
        down = int(orig_sr) // g
        out = resample_poly(audio.astype(np.float32), up, down)
        return out.astype(np.float32)
    except Exception:
        ratio = 16000.0 / float(orig_sr)
        new_len = max(1, int(round(audio.size * ratio)))
        x_old = np.linspace(0.0, 1.0, audio.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
        return np.interp(x_new, x_old, audio).astype(np.float32)


def enhance_speech_audio(samples_16k: np.ndarray) -> np.ndarray:
    """Apply 85Hz high-pass filter, adaptive spectral subtraction denoising, silence trim, and loudness norm."""
    audio = np.asarray(samples_16k, dtype=np.float32).flatten()
    if audio.size < 1600:
        return audio

    # Remove DC offset
    audio = audio - float(np.mean(audio))

    try:
        from scipy.signal import butter, istft, sosfiltfilt, stft

        # 1. 4th-order Butterworth high-pass at 85 Hz (removes fan hum, desk thumps, pops)
        sos = butter(4, 85.0, btype="highpass", fs=16000.0, output="sos")
        audio = sosfiltfilt(sos, audio).astype(np.float32)

        # 2. Gentle adaptive spectral subtraction using quietest 20% of STFT frames
        n_fft = 512
        hop = 128
        if audio.size >= n_fft * 3:
            _f, _t, Z = stft(audio, fs=16000.0, nperseg=n_fft, noverlap=n_fft - hop)
            mag = np.abs(Z)
            phase = np.angle(Z)
            frame_energy = np.mean(mag * mag, axis=0)
            k = max(1, int(round(mag.shape[1] * 0.20)))
            quiet_idx = np.argpartition(frame_energy, k - 1)[:k]
            noise_profile = np.median(mag[:, quiet_idx], axis=1, keepdims=True)
            # Attenuate steady background noise while keeping natural voice floor
            alpha = 0.82
            floor = 0.16
            mag_clean = np.maximum(mag - alpha * noise_profile, floor * mag)
            Z_clean = mag_clean * np.exp(1j * phase)
            _t2, denoised = istft(Z_clean, fs=16000.0, nperseg=n_fft, noverlap=n_fft - hop)
            audio = denoised[: audio.size].astype(np.float32)
    except Exception:
        pass

    # 3. Trim excess leading/trailing silence while keeping 200ms padding
    frame_len = 320  # 20ms at 16kHz
    n_frames = audio.size // frame_len
    if n_frames > 10:
        frames = audio[: n_frames * frame_len].reshape(n_frames, frame_len)
        rms_per_frame = np.sqrt(np.mean(frames * frames, axis=1))
        noise_est = float(np.percentile(rms_per_frame, 20))
        thr = max(0.008, noise_est * 2.4)
        active = np.where(rms_per_frame >= thr)[0]
        if active.size > 0:
            pad_frames = 10  # 200ms
            start = max(0, int(active[0]) - pad_frames) * frame_len
            end = min(audio.size, (int(active[-1]) + 1 + pad_frames) * frame_len)
            if end - start >= 3200:
                audio = audio[start:end]

    # 4. RMS loudness normalization to -18 dBFS (target 0.125) + smooth tanh limiter
    rms = float(np.sqrt(np.mean(audio * audio))) if audio.size else 0.0
    if rms > 1e-4:
        gain = min(14.0, 0.125 / rms)
        audio = audio * gain
    audio = np.tanh(audio * 1.15).astype(np.float32) / np.tanh(1.15)
    return np.clip(audio, -1.0, 1.0).astype(np.float32)


def _float32_to_wav_bytes(audio_16k: np.ndarray) -> bytes:
    pcm = np.clip(audio_16k * 32767.0, -32768.0, 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class VoiceRecorder:
    """Adaptive voice recorder with live noise floor, DSP denoising, faster-whisper STT, and Google fallback."""

    TARGET_SR = 16000
    PRE_ROLL_SECONDS = 0.45
    SILENCE_STOP_SECONDS = 1.15
    MIN_SPEECH_SECONDS = 0.20
    MAX_DURATION_SECONDS = 25.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model_lock = threading.Lock()
        self._whisper_model = None
        self._whisper_model_name = ""
        self._whisper_loading = False
        self._whisper_error = ""

        self._recording = False
        self._cancelled = False
        self._chunks: list[np.ndarray] = []
        self._pre_roll: deque[np.ndarray] = deque()
        self._speech_started = False
        self._speech_duration = 0.0
        self._last_loud_at = 0.0
        self._started_at = 0.0
        self._noise_floor = 0.008
        self._device_sr = 16000
        self._thread: Optional[threading.Thread] = None

        self._language = "ru-RU"
        self._engine = "auto"
        self._model_name = "small"
        self._mic_device = ""
        self._on_level: Optional[Callable[[float], None]] = None
        self._on_transcribing: Optional[Callable[[], None]] = None
        self._on_result: Optional[Callable[[VoiceResult], None]] = None
        self._on_error: Optional[Callable[[str], None]] = None

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def warmup(self, model_name: str = "small") -> None:
        """Load faster-whisper model in background so first mic press is instant."""
        with self._model_lock:
            if self._whisper_model is not None and self._whisper_model_name == model_name:
                return
            if self._whisper_loading:
                return
        threading.Thread(target=self._ensure_whisper, args=(model_name,), daemon=True, name="SkydiveWhisperWarm").start()

    def _ensure_whisper(self, model_name: str = "small"):
        with self._model_lock:
            if self._whisper_model is not None and self._whisper_model_name == model_name:
                return self._whisper_model
            self._whisper_loading = True
        try:
            from faster_whisper import WhisperModel

            threads = min(8, max(2, os.cpu_count() or 4))
            model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=threads)
            with self._model_lock:
                self._whisper_model = model
                self._whisper_model_name = model_name
                self._whisper_error = ""
                self._whisper_loading = False
            return model
        except Exception as exc:
            with self._model_lock:
                self._whisper_error = str(exc)
                self._whisper_loading = False
            return None

    def start(
        self,
        language: str = "ru-RU",
        engine: str = "auto",
        model_name: str = "small",
        mic_device: str = "",
        on_level: Optional[Callable[[float], None]] = None,
        on_transcribing: Optional[Callable[[], None]] = None,
        on_result: Optional[Callable[[VoiceResult], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Start recording with adaptive noise floor and pre-roll buffer."""
        with self._lock:
            if self._recording:
                return False
            self._recording = True
            self._cancelled = False
            self._chunks = []
            self._pre_roll = deque()
            self._speech_started = False
            self._speech_duration = 0.0
            self._started_at = time.time()
            self._last_loud_at = self._started_at
            self._noise_floor = 0.008
            self._language = language or "ru-RU"
            self._engine = (engine or "auto").lower()
            self._model_name = model_name or "small"
            self._mic_device = mic_device or ""
            self._on_level = on_level
            self._on_transcribing = on_transcribing
            self._on_result = on_result
            self._on_error = on_error

        self._thread = threading.Thread(target=self._record_worker, daemon=True, name="SkydiveVoice")
        self._thread.start()
        return True

    def stop_and_transcribe(self) -> None:
        with self._lock:
            self._recording = False

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._recording = False

    def _build_initial_prompt(self, windows: list[str]) -> str:
        base = (
            "Голосовые команды для управления компьютером: открой, закрой, найди, покажи, "
            "сколько время, включи, выключи, нажми, напиши, Skydive, Antigravity, Firefox, "
            "Chrome, Discord, ChatGPT, YouTube, Telegram, VS Code, Ctrl+C, Ctrl+V."
        )
        short_wins = []
        for w in windows[:6]:
            if "Antigravity Skydive" in w:
                continue
            part = w.split(" - ")[-1].strip()[:24]
            if part and part not in short_wins:
                short_wins.append(part)
        if short_wins:
            base += " Открытые окна: " + ", ".join(short_wins) + "."
        return base

    def _transcribe_whisper(self, audio_16k: np.ndarray, lang: str, model_name: str, windows: list[str]) -> Optional[str]:
        with self._model_lock:
            model = self._whisper_model if self._whisper_model_name == model_name else None
            loading = self._whisper_loading
        if model is None:
            if self._engine == "whisper" or not loading:
                model = self._ensure_whisper(model_name)
            if model is None:
                return None

        whisper_lang = "ru" if lang.lower().startswith("ru") else ("en" if lang.lower().startswith("en") else None)
        prompt = self._build_initial_prompt(windows)
        segments, _info = model.transcribe(
            audio_16k,
            language=whisper_lang,
            beam_size=1,
            best_of=1,
            temperature=0.0,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 350, "speech_pad_ms": 180},
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
        return " ".join(parts).strip()

    def _transcribe_google(self, audio_16k: np.ndarray, lang: str) -> str:
        import speech_recognition as sr

        wav_bytes = _float32_to_wav_bytes(audio_16k)
        recognizer = sr.Recognizer()
        with sr.AudioFile(io.BytesIO(wav_bytes)) as source:
            audio = recognizer.record(source)
        res = recognizer.recognize_google(audio, language=lang, show_all=True)
        if isinstance(res, dict) and res.get("alternative"):
            alts = res["alternative"]
            # Prefer highest confidence when available
            best = max(alts, key=lambda a: float(a.get("confidence", 0.0)))
            return str(best.get("transcript", "")).strip()
        if isinstance(res, str):
            return res.strip()
        return ""

    def _record_worker(self) -> None:
        try:
            import sounddevice as sd
        except Exception as exc:
            with self._lock:
                self._recording = False
            if self._on_error:
                self._on_error(f"Нет модуля sounddevice: {exc}")
            return

        try:
            dev_idx, native_sr = resolve_input_device(self._mic_device)
        except Exception:
            dev_idx, native_sr = None, 16000
        self._device_sr = native_sr
        blocksize = max(512, int(round(native_sr * 0.032)))  # ~32ms blocks
        pre_roll_blocks = max(4, int(round(self.PRE_ROLL_SECONDS / (blocksize / native_sr))))
        block_dur = blocksize / float(native_sr)

        def _audio_cb(indata, _frames, _time_info, _status) -> None:
            with self._lock:
                if not self._recording:
                    return
                chunk = indata[:, 0].copy().astype(np.float32)

            rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
            now = time.time()

            with self._lock:
                elapsed = now - self._started_at
                # Adaptive noise floor tracking during initial calm period and quiet frames
                if elapsed < 0.30:
                    self._noise_floor = 0.7 * self._noise_floor + 0.3 * rms
                elif not self._speech_started and rms < max(0.025, self._noise_floor * 2.0):
                    self._noise_floor = 0.94 * self._noise_floor + 0.06 * rms

                thr = max(0.011, self._noise_floor * 2.6 + 0.006)
                rel = max(0.0, rms - self._noise_floor * 1.15)
                level = max(0.0, min(1.0, math.sqrt(rel / max(0.025, thr * 3.0))))

                if rms >= thr:
                    if not self._speech_started:
                        self._speech_started = True
                        # Flush pre-roll so the opening syllable isn't clipped
                        self._chunks.extend(self._pre_roll)
                        self._pre_roll.clear()
                    self._speech_duration += block_dur
                    self._last_loud_at = now
                    self._chunks.append(chunk)
                else:
                    if self._speech_started:
                        self._chunks.append(chunk)
                    else:
                        self._pre_roll.append(chunk)
                        while len(self._pre_roll) > pre_roll_blocks:
                            self._pre_roll.popleft()

            if self._on_level:
                try:
                    self._on_level(level)
                except Exception:
                    pass

        try:
            with sd.InputStream(
                device=dev_idx,
                samplerate=native_sr,
                channels=1,
                dtype="float32",
                blocksize=blocksize,
                callback=_audio_cb,
            ):
                while True:
                    time.sleep(0.04)
                    with self._lock:
                        rec = self._recording
                        cancelled = self._cancelled
                        speech_started = self._speech_started
                        speech_dur = self._speech_duration
                        last_loud = self._last_loud_at
                        started = self._started_at
                    now = time.time()
                    if not rec or cancelled:
                        break
                    if (now - started) >= self.MAX_DURATION_SECONDS:
                        with self._lock:
                            self._recording = False
                        break
                    if speech_started and speech_dur >= self.MIN_SPEECH_SECONDS and (now - last_loud) >= self.SILENCE_STOP_SECONDS:
                        with self._lock:
                            self._recording = False
                        break
        except Exception as exc:
            with self._lock:
                self._recording = False
            if self._on_error:
                self._on_error(f"Микрофон недоступен: {exc}")
            return

        if self._on_level:
            try:
                self._on_level(0.0)
            except Exception:
                pass

        with self._lock:
            cancelled = self._cancelled
            # If user manually clicked Send before adaptive threshold triggered, use pre_roll buffer
            raw_list = self._chunks if self._chunks else list(self._pre_roll)
            lang = self._language
            engine = self._engine
            model_name = self._model_name
            self._chunks = []
            self._pre_roll.clear()

        if cancelled:
            return

        if not raw_list:
            if self._on_error:
                self._on_error("Тишина — речь не услышана")
            return

        raw_audio = np.concatenate(raw_list).astype(np.float32)
        if raw_audio.size < int(native_sr * 0.25):
            if self._on_error:
                self._on_error("Слишком короткая запись")
            return

        if self._on_transcribing:
            try:
                self._on_transcribing()
            except Exception:
                pass

        t0 = time.time()
        try:
            audio_16k = resample_to_16k(raw_audio, native_sr)
            clean_16k = enhance_speech_audio(audio_16k)
            active_win = win32_input.get_active_window()
            open_wins = win32_input.list_windows(10)

            raw_text = ""
            used_engine = ""

            if engine in ("auto", "whisper"):
                wt = self._transcribe_whisper(clean_16k, lang, model_name, open_wins)
                if wt:
                    raw_text = wt
                    used_engine = f"whisper:{model_name}"

            if not raw_text and engine in ("auto", "google"):
                gt = self._transcribe_google(clean_16k, lang)
                if gt:
                    raw_text = gt
                    used_engine = "google"

            if not raw_text:
                if self._on_error:
                    self._on_error("Речь не распознана")
                return

            corrected, modified = voice_corrector.correct_voice_text(
                raw_text=raw_text,
                active_window=active_win,
                open_windows=open_wins,
                gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
            )
            if not corrected:
                if self._on_error:
                    self._on_error("Речь не распознана")
                return

            elapsed_ms = int((time.time() - t0) * 1000)
            if self._on_result:
                self._on_result(
                    VoiceResult(
                        raw_text=raw_text,
                        corrected_text=corrected,
                        engine=used_engine,
                        modified=modified,
                        elapsed_ms=elapsed_ms,
                    )
                )
        except Exception as exc:
            err_name = type(exc).__name__
            if err_name == "UnknownValueError":
                msg = "Речь не распознана"
            elif err_name == "RequestError":
                msg = "Сервис распознавания недоступен"
            else:
                msg = f"Ошибка голоса: {exc}"
            if self._on_error:
                self._on_error(msg)

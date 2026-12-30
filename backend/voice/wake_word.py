"""
Custom Record-to-Enroll Wake Word Engine & Cached faster-whisper STT.

Provides:
  1. Thread-safe singleton WhisperModel cache (zero temp-file disk I/O).
  2. Pure-NumPy Log-Mel Spectrogram + DTW acoustic template matching.
  3. Personalized Whisper phonetic alias verification harvested during enrollment.
  4. WakeWordManager for enrolling 3-5 user samples, noise calibration, and live testing.
"""
from difflib import SequenceMatcher
import io
import json
import os
import re
import threading
import wave
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SAMPLE_RATE = 16000
WAKE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "wake_word")
SAMPLES_DIR = os.path.join(WAKE_DIR, "samples")
PROFILE_PATH = os.path.join(WAKE_DIR, "profile.json")
TEMPLATES_PATH = os.path.join(WAKE_DIR, "templates.npz")

SENSITIVITY_PRESETS = {
    "strict": {"acoustic_thresh": 0.72, "phonetic_thresh": 0.78},
    "balanced": {"acoustic_thresh": 0.62, "phonetic_thresh": 0.66},
    "sensitive": {"acoustic_thresh": 0.54, "phonetic_thresh": 0.58},
}

DEFAULT_WHISPER_MODEL = "small"

_whisper_lock = threading.Lock()
_whisper_models: Dict[str, Any] = {}


def _recommended_cpu_threads() -> int:
    return min(8, max(4, (os.cpu_count() or 4) // 2))


_HALLUCINATION_RE = re.compile(
    r"^\s*(?:\[?(?:blank[_\s]?audio|silence|music|applause|laughter|inaudible)\]?|"
    r"\((?:silence|music|applause|laughter|inaudible)\)|"
    r"thank(?:s|\s+you)(?:\s+(?:so\s+much|very\s+much))?(?:\s+for\s+(?:watching|listening))?\.?|"
    r"please\s+subscribe\.?|"
    r"subtitles?\s+by\b.*|"
    r"you\.?|"
    r"[\s.,!?;:\-…]+)\s*$",
    re.IGNORECASE,
)


def _clean_transcript(text: str) -> str:
    """Remove common Whisper silence hallucinations and excess whitespace."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    # Strip inline Whisper artifacts like [BLANK_AUDIO] or (music)
    cleaned = re.sub(
        r"\[(?:blank[_\s]?audio|silence|music|applause|laughter|inaudible)\]|\((?:silence|music|applause|laughter|inaudible)\)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned or _HALLUCINATION_RE.match(cleaned):
        return ""
    return cleaned


def _normalize_pcm_for_stt(pcm: np.ndarray) -> np.ndarray:
    """Remove DC offset and gently boost very quiet speech without amplifying silence."""
    arr = pcm.astype(np.float32, copy=True)
    if arr.size == 0:
        return arr
    arr -= float(np.mean(arr))
    peak = float(np.max(np.abs(arr)))
    rms = float(np.sqrt(np.mean(arr ** 2)))
    if rms >= 0.004 and 0.0 < peak < 0.25:
        gain = min(0.6 / peak, 8.0)
        arr = np.clip(arr * gain, -1.0, 1.0)
    return arr


def check_whisper_available() -> Tuple[bool, str]:
    try:
        import faster_whisper  # noqa: F401
        return True, "faster_whisper"
    except ImportError:
        pass
    try:
        import whisper  # noqa: F401
        return True, "openai_whisper"
    except ImportError:
        pass
    return False, ""


def get_whisper_model(model_size: str = DEFAULT_WHISPER_MODEL):
    """Load and cache faster_whisper.WhisperModel in memory."""
    size = (model_size or DEFAULT_WHISPER_MODEL).strip()
    if size in _whisper_models:
        return _whisper_models[size]
    with _whisper_lock:
        if size in _whisper_models:
            return _whisper_models[size]
        from faster_whisper import WhisperModel
        model = WhisperModel(
            size,
            device="cpu",
            compute_type="int8",
            cpu_threads=_recommended_cpu_threads(),
        )
        _whisper_models[size] = model
        return model


def warmup_whisper_sync(model_size: str = DEFAULT_WHISPER_MODEL) -> Dict[str, Any]:
    avail, mod = check_whisper_available()
    if not avail:
        return {"warmed": False, "reason": "No Whisper engine installed"}
    if mod == "faster_whisper":
        get_whisper_model(model_size)
        return {"warmed": True, "model": f"faster-whisper/{model_size}"}
    return {"warmed": True, "model": mod}


def decode_wav_to_float32(wav_bytes: bytes) -> Tuple[np.ndarray, int]:
    """Decode WAV bytes (mono/stereo PCM16) into 16kHz mono float32 numpy array."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sr = wf.getframerate()
        frames = wf.readframes(wf.getnframes())

    if sampwidth == 2:
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        arr = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth}")

    if channels > 1:
        arr = arr.reshape(-1, channels).mean(axis=1)

    if sr != SAMPLE_RATE and arr.size > 0:
        # Linear resample to 16kHz
        ratio = SAMPLE_RATE / float(sr)
        new_len = max(1, int(round(arr.size * ratio)))
        old_idx = np.linspace(0.0, arr.size - 1, num=arr.size)
        new_idx = np.linspace(0.0, arr.size - 1, num=new_len)
        arr = np.interp(new_idx, old_idx, arr).astype(np.float32)
        sr = SAMPLE_RATE

    return arr.astype(np.float32), sr


def float32_to_wav_bytes(pcm: np.ndarray, sr: int = SAMPLE_RATE) -> bytes:
    pcm16 = (np.clip(pcm, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def transcribe_pcm_sync(
    pcm: np.ndarray,
    model_size: str = DEFAULT_WHISPER_MODEL,
    language: Optional[str] = "en",
    hotwords: Optional[str] = None,
    initial_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    """Transcribe 16kHz float32 audio directly from memory using cached Whisper."""
    avail, mod = check_whisper_available()
    if not avail:
        return {"success": False, "error": "Whisper is not installed", "text": ""}

    if pcm.size < int(SAMPLE_RATE * 0.15):
        return {"success": True, "text": "", "language": language or "en", "duration_seconds": 0.0}

    audio = _normalize_pcm_for_stt(pcm)
    try:
        if mod == "faster_whisper":
            model = get_whisper_model(model_size)
            kwargs: Dict[str, Any] = {
                "beam_size": 5,
                "temperature": 0.0,
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.6,
                "vad_filter": True,
                "vad_parameters": {
                    "threshold": 0.45,
                    "min_silence_duration_ms": 500,
                    "speech_pad_ms": 300,
                },
                "without_timestamps": True,
            }
            if language:
                kwargs["language"] = language
            if hotwords:
                kwargs["hotwords"] = hotwords
            if initial_prompt:
                kwargs["initial_prompt"] = initial_prompt
            segments, info = model.transcribe(audio, **kwargs)
            raw_text = " ".join(seg.text.strip() for seg in segments).strip()
            text = _clean_transcript(raw_text)
            return {
                "success": True,
                "text": text,
                "language": getattr(info, "language", language or "en"),
                "duration_seconds": round(len(pcm) / float(SAMPLE_RATE), 2),
                "model": f"faster-whisper/{model_size}",
            }
        else:
            import whisper
            import tempfile
            with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
                tmp.write(float32_to_wav_bytes(audio))
                tmp_path = tmp.name
            try:
                model = whisper.load_model(model_size.replace(".en", ""))
                opts: Dict[str, Any] = {}
                if language:
                    opts["language"] = language
                if initial_prompt:
                    opts["initial_prompt"] = initial_prompt
                res = model.transcribe(tmp_path, **opts)
                return {
                    "success": True,
                    "text": _clean_transcript(res["text"]),
                    "language": res.get("language", "en"),
                    "duration_seconds": round(len(pcm) / float(SAMPLE_RATE), 2),
                    "model": f"openai-whisper/{model_size}",
                }
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
    except Exception as exc:
        return {"success": False, "error": str(exc), "text": ""}


# ── Acoustic Feature Extraction (Log-Mel + DTW) ───────────────────────────────

def _hz_to_mel(hz: float) -> float:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: float) -> float:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_mel_filterbank(
    n_mels: int = 24, n_fft: int = 512, sr: int = SAMPLE_RATE, fmin: float = 80.0, fmax: float = 7600.0
) -> np.ndarray:
    low_mel = _hz_to_mel(fmin)
    high_mel = _hz_to_mel(min(fmax, sr / 2.0))
    mel_points = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_points = np.array([_mel_to_hz(m) for m in mel_points])
    bins = np.floor((n_fft + 1) * hz_points / sr).astype(int)

    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center > left:
            for k in range(left, center):
                fb[m - 1, k] = (k - left) / float(center - left)
        if right > center:
            for k in range(center, right):
                fb[m - 1, k] = (right - k) / float(right - center)
    return fb


_MEL_FB = _build_mel_filterbank()
_HANN_400 = np.hanning(400).astype(np.float32)


def trim_speech(pcm: np.ndarray, noise_floor: float = 0.008) -> np.ndarray:
    """Trim leading and trailing silence using an adaptive 20ms frame RMS gate."""
    if pcm.size < 320:
        return pcm
    frame_len = 320  # 20ms
    n_frames = pcm.size // frame_len
    if n_frames == 0:
        return pcm
    frames = pcm[: n_frames * frame_len].reshape(n_frames, frame_len)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    peak = float(np.max(rms)) if rms.size else 0.0
    thresh = max(noise_floor * 2.0, peak * 0.16, 0.006)
    active = np.where(rms >= thresh)[0]
    if active.size == 0:
        return np.array([], dtype=np.float32)
    start_f = max(0, int(active[0]) - 2)
    end_f = min(n_frames, int(active[-1]) + 3)
    return pcm[start_f * frame_len : end_f * frame_len]


def extract_log_mel(pcm: np.ndarray) -> np.ndarray:
    """Return CMVN + L2-normalized Log-Mel frames of shape (T, 24)."""
    if pcm.size < 400:
        return np.zeros((0, 24), dtype=np.float32)
    hop = 160  # 10ms
    win = 400  # 25ms
    n_frames = 1 + (pcm.size - win) // hop
    if n_frames < 4:
        return np.zeros((0, 24), dtype=np.float32)

    # Pre-emphasis
    emph = np.append(pcm[0], pcm[1:] - 0.97 * pcm[:-1]).astype(np.float32)
    idx = np.arange(win)[None, :] + (np.arange(n_frames) * hop)[:, None]
    frames = emph[idx] * _HANN_400[None, :]
    spec = np.fft.rfft(frames, n=512, axis=1)
    power = (np.abs(spec) ** 2) / 512.0
    mel = np.dot(power, _MEL_FB.T)
    log_mel = np.log(np.maximum(mel, 1e-7)).astype(np.float32)

    # Per-utterance CMVN + unit-L2 per frame
    mean = np.mean(log_mel, axis=0, keepdims=True)
    std = np.std(log_mel, axis=0, keepdims=True) + 1e-5
    normed = (log_mel - mean) / std
    row_norms = np.linalg.norm(normed, axis=1, keepdims=True) + 1e-6
    return (normed / row_norms).astype(np.float32)


def dtw_cosine_similarity(feat_a: np.ndarray, feat_b: np.ndarray) -> float:
    """Compute length-normalized DTW cosine similarity in [0.0, 1.0]."""
    n, m = feat_a.shape[0], feat_b.shape[0]
    if n < 4 or m < 4:
        return 0.0
    # Reject huge length mismatches (>2.6x) early
    if max(n, m) / float(min(n, m)) > 2.6:
        return 0.0

    # Cosine distance matrix in [0, 2]
    sim_mat = np.clip(np.dot(feat_a, feat_b.T), -1.0, 1.0)
    dist_mat = 1.0 - sim_mat

    dp = np.full((n + 1, m + 1), np.inf, dtype=np.float32)
    dp[0, 0] = 0.0
    band = max(abs(n - m) + 8, int(max(n, m) * 0.4))

    for i in range(1, n + 1):
        j_start = max(1, i - band)
        j_end = min(m, i + band)
        for j in range(j_start, j_end + 1):
            cost = dist_mat[i - 1, j - 1]
            dp[i, j] = cost + min(dp[i - 1, j], dp[i, j - 1], dp[i - 1, j - 1])

    total_cost = float(dp[n, m])
    avg_dist = total_cost / float(max(n, m))
    return float(np.clip(1.0 - avg_dist, 0.0, 1.0))


def _normalize_phrase(text: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", (text or "").lower()).strip()


def _phonetic_similarity(transcript: str, candidates: List[str]) -> Tuple[float, str]:
    """Compare transcript against canonical phrase & personalized Whisper aliases."""
    norm_t = _normalize_phrase(transcript)
    if not norm_t or not candidates:
        return 0.0, ""
    best_score = 0.0
    best_alias = ""
    t_words = norm_t.split()

    for cand in candidates:
        norm_c = _normalize_phrase(cand)
        if not norm_c:
            continue
        if norm_c in norm_t:
            return 1.0, cand
        ratio = SequenceMatcher(None, norm_t, norm_c).ratio()
        # Check sliding word window of same word count
        c_words = norm_c.split()
        if len(t_words) >= len(c_words) and c_words:
            w_len = len(c_words)
            for idx in range(len(t_words) - w_len + 1):
                sub = " ".join(t_words[idx : idx + w_len])
                ratio = max(ratio, SequenceMatcher(None, sub, norm_c).ratio())
        if ratio > best_score:
            best_score = ratio
            best_alias = cand

    return round(best_score, 3), best_alias


class WakeWordManager:
    """Manages custom recorded wake-word profiles, enrollment, and detection."""

    def __init__(self):
        self._lock = threading.Lock()
        self._profile: Optional[Dict[str, Any]] = None
        self._templates: List[np.ndarray] = []
        self._load()

    def _load(self) -> None:
        if os.path.exists(PROFILE_PATH):
            try:
                with open(PROFILE_PATH, "r") as f:
                    self._profile = json.load(f)
            except Exception:
                self._profile = None
        if os.path.exists(TEMPLATES_PATH):
            try:
                data = np.load(TEMPLATES_PATH)
                self._templates = [data[k] for k in sorted(data.files)]
            except Exception:
                self._templates = []

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            prof = dict(self._profile) if self._profile else None
            tpl_count = len(self._templates)
        return {
            "enrolled": bool(prof and tpl_count > 0),
            "profile": prof,
            "template_count": tpl_count,
            "whisper_available": check_whisper_available()[0],
        }

    def set_sensitivity(self, sensitivity: str) -> Dict[str, Any]:
        if sensitivity not in SENSITIVITY_PRESETS:
            raise ValueError(f"Invalid sensitivity '{sensitivity}'")
        with self._lock:
            if not self._profile:
                self._profile = {"phrase": "hey aegis", "aliases": ["hey aegis"], "noise_floor": 0.008}
            self._profile["sensitivity"] = sensitivity
            os.makedirs(WAKE_DIR, exist_ok=True)
            with open(PROFILE_PATH, "w") as f:
                json.dump(self._profile, f, indent=2)
        return self.get_status()

    def calibrate_noise(self, pcm: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(pcm ** 2))) if pcm.size else 0.008
        noise_floor = float(np.clip(rms * 1.35, 0.004, 0.08))
        with self._lock:
            if self._profile:
                self._profile["noise_floor"] = round(noise_floor, 5)
                os.makedirs(WAKE_DIR, exist_ok=True)
                with open(PROFILE_PATH, "w") as f:
                    json.dump(self._profile, f, indent=2)
        return noise_floor

    def delete_profile(self) -> None:
        with self._lock:
            self._profile = None
            self._templates = []
            for p in (PROFILE_PATH, TEMPLATES_PATH):
                if os.path.exists(p):
                    os.unlink(p)
            if os.path.isdir(SAMPLES_DIR):
                for fn in os.listdir(SAMPLES_DIR):
                    try:
                        os.unlink(os.path.join(SAMPLES_DIR, fn))
                    except Exception:
                        pass

    def enroll_samples(
        self,
        phrase: str,
        pcm_samples: List[np.ndarray],
        sensitivity: str = "balanced",
        noise_pcm: Optional[np.ndarray] = None,
    ) -> Dict[str, Any]:
        """Enroll 2-6 voice samples of a custom wake phrase."""
        clean_phrase = (phrase or "").strip()
        if not clean_phrase:
            raise ValueError("Wake phrase cannot be empty")
        if len(pcm_samples) < 2:
            raise ValueError("Record at least 2 samples (3-5 recommended) for accurate wake-word registration")
        if sensitivity not in SENSITIVITY_PRESETS:
            sensitivity = "balanced"

        noise_floor = 0.008
        if noise_pcm is not None and noise_pcm.size > 1600:
            noise_floor = float(np.clip(np.sqrt(np.mean(noise_pcm ** 2)) * 1.35, 0.004, 0.08))

        os.makedirs(SAMPLES_DIR, exist_ok=True)
        for old in os.listdir(SAMPLES_DIR):
            try:
                os.unlink(os.path.join(SAMPLES_DIR, old))
            except Exception:
                pass

        templates: List[np.ndarray] = []
        aliases: List[str] = [clean_phrase]
        sample_stats: List[Dict[str, Any]] = []

        for idx, raw_pcm in enumerate(pcm_samples):
            trimmed = trim_speech(raw_pcm, noise_floor=noise_floor)
            if trimmed.size < int(SAMPLE_RATE * 0.25):
                raise ValueError(f"Sample {idx + 1} was too quiet or short. Please speak clearly.")
            feat = extract_log_mel(trimmed)
            if feat.shape[0] < 8:
                raise ValueError(f"Sample {idx + 1} could not produce valid acoustic frames.")

            templates.append(feat)
            wav_path = os.path.join(SAMPLES_DIR, f"sample_{idx}.wav")
            with open(wav_path, "wb") as f:
                f.write(float32_to_wav_bytes(trimmed))

            # Harvest personalized Whisper transcription alias for this user's accent
            tr = transcribe_pcm_sync(trimmed, model_size=DEFAULT_WHISPER_MODEL, hotwords=clean_phrase)
            heard = (tr.get("text") or "").strip()
            if heard and _normalize_phrase(heard) and _normalize_phrase(heard) not in [
                _normalize_phrase(a) for a in aliases
            ]:
                aliases.append(heard)

            sample_stats.append({
                "index": idx,
                "duration_seconds": round(trimmed.size / float(SAMPLE_RATE), 2),
                "heard_as": heard,
            })

        # Measure intra-speaker template consistency
        consistency_scores = []
        for i in range(len(templates)):
            for j in range(i + 1, len(templates)):
                consistency_scores.append(dtw_cosine_similarity(templates[i], templates[j]))
        avg_consistency = round(float(np.mean(consistency_scores)), 3) if consistency_scores else 1.0

        profile = {
            "phrase": clean_phrase,
            "aliases": aliases,
            "sensitivity": sensitivity,
            "noise_floor": round(noise_floor, 5),
            "sample_count": len(templates),
            "consistency": avg_consistency,
            "samples": sample_stats,
            "enrolled_at": datetime.now().isoformat(),
        }

        with self._lock:
            np.savez(TEMPLATES_PATH, **{f"t_{i}": t for i, t in enumerate(templates)})
            with open(PROFILE_PATH, "w") as f:
                json.dump(profile, f, indent=2)
            self._profile = profile
            self._templates = templates

        return self.get_status()

    def detect(self, pcm: np.ndarray, verify_phonetic: bool = True) -> Dict[str, Any]:
        """Evaluate whether a short PCM window matches the enrolled custom wake word."""
        with self._lock:
            prof = dict(self._profile) if self._profile else None
            templates = list(self._templates)

        if not prof or not templates:
            return {"detected": False, "reason": "No wake word enrolled", "acoustic_score": 0.0, "phonetic_score": 0.0}

        noise_floor = float(prof.get("noise_floor", 0.008))
        trimmed = trim_speech(pcm, noise_floor=noise_floor)
        if trimmed.size < int(SAMPLE_RATE * 0.25) or trimmed.size > int(SAMPLE_RATE * 3.5):
            return {"detected": False, "reason": "No valid speech burst", "acoustic_score": 0.0, "phonetic_score": 0.0}

        feat = extract_log_mel(trimmed)
        if feat.shape[0] < 8:
            return {"detected": False, "reason": "Insufficient frames", "acoustic_score": 0.0, "phonetic_score": 0.0}

        acoustic_scores = [dtw_cosine_similarity(feat, tpl) for tpl in templates]
        acoustic_score = round(float(max(acoustic_scores)), 3)

        preset = SENSITIVITY_PRESETS.get(prof.get("sensitivity", "balanced"), SENSITIVITY_PRESETS["balanced"])
        a_thresh = preset["acoustic_thresh"]
        p_thresh = preset["phonetic_thresh"]

        # Fast rejection before invoking Whisper
        if acoustic_score < (a_thresh - 0.14):
            return {
                "detected": False,
                "acoustic_score": acoustic_score,
                "phonetic_score": 0.0,
                "combined_score": acoustic_score,
                "transcript": "",
                "phrase": prof["phrase"],
            }

        phonetic_score = 0.0
        transcript = ""
        matched_alias = ""
        whisper_ok = check_whisper_available()[0]

        if verify_phonetic and whisper_ok:
            tr = transcribe_pcm_sync(trimmed, model_size=DEFAULT_WHISPER_MODEL, hotwords=prof["phrase"])
            transcript = (tr.get("text") or "").strip()
            candidates = [prof["phrase"]] + list(prof.get("aliases") or [])
            phonetic_score, matched_alias = _phonetic_similarity(transcript, candidates)
            detected = (
                (phonetic_score >= p_thresh and acoustic_score >= a_thresh - 0.06)
                or (phonetic_score >= 0.88 and acoustic_score >= 0.48)
            )
            combined = round(0.45 * acoustic_score + 0.55 * phonetic_score, 3)
        else:
            detected = acoustic_score >= a_thresh
            combined = acoustic_score

        return {
            "detected": bool(detected),
            "acoustic_score": acoustic_score,
            "phonetic_score": phonetic_score,
            "combined_score": combined,
            "transcript": transcript,
            "matched_alias": matched_alias,
            "phrase": prof["phrase"],
        }


wake_word_manager = WakeWordManager()

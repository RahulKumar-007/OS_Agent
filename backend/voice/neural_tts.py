"""
Specialized Human-Grade Neural TTS Engine for AEGIS Companion Mode.

Primary engine: Kokoro-82M ONNX (local, real-time CPU neural synthesis with
crisp British & studio assistant voices such as bm_george / bm_lewis).
Fallbacks: Piper TTS -> espeak-ng/pyttsx3 WAV rendering (flagged as fallback).
Includes spoken-text normalization, sentence chunking, and NumPy Studio Vocal DSP.
"""
from collections import OrderedDict
import asyncio
import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np

MODEL_DIR = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "data", "voice_models", "kokoro"
)
MODEL_FILE = os.path.join(MODEL_DIR, "kokoro-v1.0.int8.onnx")
MODEL_FILE_FP32 = os.path.join(MODEL_DIR, "kokoro-v1.0.onnx")
VOICES_FILE = os.path.join(MODEL_DIR, "voices-v1.0.bin")

KOKORO_RELEASE_BASE = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
)
MODEL_URL = f"{KOKORO_RELEASE_BASE}/kokoro-v1.0.int8.onnx"
VOICES_URL = f"{KOKORO_RELEASE_BASE}/voices-v1.0.bin"

VOICE_PROFILES: Dict[str, Dict[str, Any]] = {
    "jarvis": {
        "id": "jarvis",
        "label": "J.A.R.V.I.S. (British Studio)",
        "description": "Calm, articulate British AI butler cadence",
        "kokoro_voice": "bm_george",
        "lang": "en-gb",
        "speed": 0.98,
        "dsp_preset": "jarvis_studio",
    },
    "alfred": {
        "id": "alfred",
        "label": "Alfred (Deep British)",
        "description": "Composed, deeper British studio voice",
        "kokoro_voice": "bm_lewis",
        "lang": "en-gb",
        "speed": 0.96,
        "dsp_preset": "jarvis_studio",
    },
    "daniel": {
        "id": "daniel",
        "label": "Daniel (Crisp UK)",
        "description": "Balanced British neutral assistant",
        "kokoro_voice": "bm_daniel",
        "lang": "en-gb",
        "speed": 1.0,
        "dsp_preset": "natural",
    },
    "atlas": {
        "id": "atlas",
        "label": "Atlas (US Studio)",
        "description": "Warm, confident American studio voice",
        "kokoro_voice": "am_michael",
        "lang": "en-us",
        "speed": 0.99,
        "dsp_preset": "studio",
    },
    "nova": {
        "id": "nova",
        "label": "Nova (Warm US)",
        "description": "Natural, expressive conversational assistant",
        "kokoro_voice": "af_heart",
        "lang": "en-us",
        "speed": 1.0,
        "dsp_preset": "natural",
    },
    "aria": {
        "id": "aria",
        "label": "Aria (Polished UK)",
        "description": "Clear, poised British assistant",
        "kokoro_voice": "bf_emma",
        "lang": "en-gb",
        "speed": 1.0,
        "dsp_preset": "natural",
    },
}

_kokoro_lock = threading.Lock()
_kokoro_instance = None
_tts_cache_lock = threading.Lock()
_tts_wav_cache: "OrderedDict[tuple, Tuple[bytes, Dict[str, Any]]]" = OrderedDict()
_TTS_CACHE_MAX_ITEMS = 128
_download_lock = asyncio.Lock()
_download_state: Dict[str, Any] = {
    "status": "idle",  # idle | downloading | ready | error
    "progress_pct": 0.0,
    "current_file": "",
    "bytes_downloaded": 0,
    "total_bytes": 0,
    "error": None,
}


def _active_model_path() -> Optional[str]:
    if os.path.exists(MODEL_FILE) and os.path.getsize(MODEL_FILE) > 1_000_000:
        return MODEL_FILE
    if os.path.exists(MODEL_FILE_FP32) and os.path.getsize(MODEL_FILE_FP32) > 1_000_000:
        return MODEL_FILE_FP32
    return None


def is_neural_pack_installed() -> bool:
    return bool(
        _active_model_path()
        and os.path.exists(VOICES_FILE)
        and os.path.getsize(VOICES_FILE) > 100_000
    )


def get_neural_tts_status() -> Dict[str, Any]:
    kokoro_pkg = False
    try:
        import kokoro_onnx  # noqa: F401
        kokoro_pkg = True
    except ImportError:
        pass

    installed = is_neural_pack_installed()
    return {
        "kokoro_package": kokoro_pkg,
        "neural_pack_installed": installed,
        "model_path": _active_model_path(),
        "voices_path": VOICES_FILE if os.path.exists(VOICES_FILE) else None,
        "piper_available": bool(shutil.which("piper")),
        "profiles": list(VOICE_PROFILES.values()),
        "download": dict(_download_state),
    }


def _get_kokoro():
    global _kokoro_instance
    if _kokoro_instance is not None:
        return _kokoro_instance
    model_path = _active_model_path()
    if not model_path or not os.path.exists(VOICES_FILE):
        return None
    with _kokoro_lock:
        if _kokoro_instance is not None:
            return _kokoro_instance
        from kokoro_onnx import Kokoro
        try:
            import onnxruntime as ort
            so = ort.SessionOptions()
            so.intra_op_num_threads = min(4, max(2, (os.cpu_count() or 4) // 2))
            so.inter_op_num_threads = 1
            so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(model_path, sess_options=so, providers=["CPUExecutionProvider"])
            _kokoro_instance = Kokoro.from_session(sess, VOICES_FILE)
        except Exception:
            _kokoro_instance = Kokoro(model_path, VOICES_FILE)
        return _kokoro_instance


def reset_kokoro_cache() -> None:
    global _kokoro_instance
    with _kokoro_lock:
        _kokoro_instance = None
    with _tts_cache_lock:
        _tts_wav_cache.clear()


# ── Text Normalization for Natural Spoken Cadence ─────────────────────────────

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_PATH_RE = re.compile(r"(?:~|/(?:home|usr|var|etc|tmp|opt|mnt|media))(?:/[^\s,;:\"'`]+)+")
_UNIT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB|ms|s)\b", re.IGNORECASE)
_EMOJI_PREFIX_RE = re.compile(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\s]+")

_UNIT_MAP = {
    "kb": "kilobytes",
    "mb": "megabytes",
    "gb": "gigabytes",
    "tb": "terabytes",
    "ms": "milliseconds",
    "s": "seconds",
}


def normalize_for_speech(text: str, max_chars: int = 420) -> str:
    """Convert rich markdown/technical text into smooth spoken prose."""
    if not text:
        return ""
    s = _CODE_BLOCK_RE.sub(" I've included the details in the thread. ", text)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub("", s)

    def _shorten_path(m: re.Match) -> str:
        raw = m.group(0).rstrip(".,)")
        parts = [p for p in raw.split("/") if p]
        if len(parts) >= 2:
            return f"{parts[-1]} in {parts[-2]}"
        return parts[-1] if parts else raw

    s = _PATH_RE.sub(_shorten_path, s)
    s = _INLINE_CODE_RE.sub(r"\1", s)
    s = re.sub(r"[*_#>|]+", " ", s)
    s = _UNIT_RE.sub(
        lambda m: f"{m.group(1)} {_UNIT_MAP.get(m.group(2).lower(), m.group(2))}",
        s,
    )
    s = _EMOJI_PREFIX_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()

    if max_chars and len(s) > max_chars:
        cut = s[:max_chars]
        last_stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if last_stop > 60:
            s = cut[: last_stop + 1]
        else:
            s = cut.rsplit(" ", 1)[0] + "."
    return s


def split_sentences(text: str) -> List[str]:
    """Split normalized speech text into natural clauses for fast first-chunk TTS."""
    clean = normalize_for_speech(text, max_chars=0)
    if not clean:
        return []
    parts = re.split(r"(?<=[.!?])\s+", clean)
    chunks: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if chunks and len(chunks[-1]) < 45 and len(chunks[-1]) + len(p) < 160:
            chunks[-1] = f"{chunks[-1]} {p}"
        else:
            chunks.append(p)
    return chunks


# ── Studio Vocal DSP Mastering (Pure NumPy) ───────────────────────────────────

def apply_studio_dsp(
    samples: np.ndarray,
    sample_rate: int,
    preset: str = "jarvis_studio",
) -> np.ndarray:
    """Apply subtle high-pass, vocal warmth, presence, and soft limiting."""
    if samples.size == 0:
        return samples
    x = np.asarray(samples, dtype=np.float32)
    if x.ndim > 1:
        x = np.mean(x, axis=-1)

    if preset != "raw":
        # 1st-order high-pass (~85 Hz) to eliminate sub-bass rumble
        rc = 1.0 / (2.0 * np.pi * 85.0)
        dt = 1.0 / float(sample_rate)
        alpha = rc / (rc + dt)
        y = np.empty_like(x)
        prev_y = 0.0
        prev_x = float(x[0])
        y[0] = 0.0
        for i in range(1, len(x)):
            cur_x = float(x[i])
            prev_y = alpha * (prev_y + cur_x - prev_x)
            y[i] = prev_y
            prev_x = cur_x
        x = y

        if preset in ("jarvis_studio", "studio"):
            # Subtle high-shelf articulation lift via pre-emphasis blend
            diff = np.diff(x, prepend=x[0])
            x = x + 0.08 * diff

    # Soft-knee limiter + target -1.5 dBFS headroom
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 1e-6:
        x = x / max(peak, 0.25)
        x = np.tanh(x * 1.15) / np.tanh(1.15) * 0.84

    # 8ms fade-in/out to prevent clicks
    fade_n = min(int(sample_rate * 0.008), x.size // 4)
    if fade_n > 1:
        ramp = np.linspace(0.0, 1.0, fade_n, dtype=np.float32)
        x[:fade_n] *= ramp
        x[-fade_n:] *= ramp[::-1]

    return np.clip(x, -0.98, 0.98)


def _float32_to_wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    pcm16 = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _fallback_wav_bytes(text: str, rate: int = 170) -> Tuple[bytes, str]:
    """Render fallback WAV via espeak-ng/pyttsx3 if neural pack isn't downloaded."""
    with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
        tmp_path = tmp.name

    try:
        espeak = shutil.which("espeak-ng") or shutil.which("espeak")
        if espeak:
            r = subprocess.run(
                [espeak, "-v", "en-gb-x-rp", "-s", str(rate), "-p", "44", "-w", tmp_path, "--", text],
                capture_output=True,
                timeout=20,
            )
            if r.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 44:
                with open(tmp_path, "rb") as f:
                    return f.read(), "espeak-ng-fallback"

        try:
            import pyttsx3
            eng = pyttsx3.init()
            eng.setProperty("rate", rate)
            eng.save_to_file(text, tmp_path)
            eng.runAndWait()
            eng.stop()
            if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 44:
                with open(tmp_path, "rb") as f:
                    return f.read(), "pyttsx3-fallback"
        except Exception:
            pass
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass

    # Silent 50ms WAV guard so audio players never receive invalid bytes
    return _float32_to_wav_bytes(np.zeros(1200, dtype=np.float32), 24000), "unavailable"


def synthesize_wav_sync(
    text: str,
    profile_id: str = "jarvis",
    speed_override: Optional[float] = None,
    dsp_preset_override: Optional[str] = None,
    normalize: bool = True,
) -> Tuple[bytes, Dict[str, Any]]:
    """
    Synthesize natural speech WAV bytes synchronously (run via asyncio.to_thread).
    Returns (wav_bytes, metadata_dict).
    """
    profile = VOICE_PROFILES.get(profile_id, VOICE_PROFILES["jarvis"])
    spoken_text = normalize_for_speech(text, max_chars=700) if normalize else text.strip()
    if not spoken_text:
        return _float32_to_wav_bytes(np.zeros(800, dtype=np.float32), 24000), {
            "engine": "empty",
            "engine_tier": "neural",
            "profile": profile["id"],
        }

    speed = float(speed_override if speed_override is not None else profile["speed"])
    speed = max(0.7, min(1.4, speed))
    dsp_preset = dsp_preset_override or profile["dsp_preset"]

    cache_key = (spoken_text, profile["id"], round(speed, 2), dsp_preset)
    with _tts_cache_lock:
        cached = _tts_wav_cache.get(cache_key)
        if cached is not None:
            _tts_wav_cache.move_to_end(cache_key)
            wav_bytes, meta = cached
            return wav_bytes, {**meta, "cache": "hit"}

    kokoro = _get_kokoro()
    if kokoro is not None:
        samples, sr = kokoro.create(
            spoken_text,
            voice=profile["kokoro_voice"],
            speed=speed,
            lang=profile["lang"],
        )
        mastered = apply_studio_dsp(samples, sr, preset=dsp_preset)
        wav_bytes = _float32_to_wav_bytes(mastered, sr)
        meta = {
            "engine": f"kokoro-onnx/{profile['kokoro_voice']}",
            "engine_tier": "neural",
            "profile": profile["id"],
            "sample_rate": sr,
            "duration_seconds": round(len(mastered) / float(sr), 2),
            "cache": "miss",
        }
        with _tts_cache_lock:
            _tts_wav_cache[cache_key] = (wav_bytes, {k: v for k, v in meta.items() if k != "cache"})
            while len(_tts_wav_cache) > _TTS_CACHE_MAX_ITEMS:
                _tts_wav_cache.popitem(last=False)
        return wav_bytes, meta

    # Optional Piper CLI fallback if user placed a .onnx model in data/voice_models/piper
    piper_bin = shutil.which("piper")
    piper_dir = os.path.join(os.path.dirname(MODEL_DIR), "piper")
    if piper_bin and os.path.isdir(piper_dir):
        onnx_models = [f for f in os.listdir(piper_dir) if f.endswith(".onnx")]
        if onnx_models:
            model_file = os.path.join(piper_dir, onnx_models[0])
            with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
                tmp_path = tmp.name
            try:
                r = subprocess.run(
                    [piper_bin, "--model", model_file, "--output_file", tmp_path],
                    input=spoken_text.encode(),
                    capture_output=True,
                    timeout=30,
                )
                if r.returncode == 0 and os.path.exists(tmp_path):
                    with open(tmp_path, "rb") as f:
                        return f.read(), {
                            "engine": f"piper/{onnx_models[0]}",
                            "engine_tier": "neural",
                            "profile": profile["id"],
                        }
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

    wav_bytes, fb_engine = _fallback_wav_bytes(spoken_text, rate=int(168 * speed))
    return wav_bytes, {
        "engine": fb_engine,
        "engine_tier": "fallback",
        "profile": profile["id"],
        "hint": "Download Kokoro Neural Voice Pack in Settings for studio-grade JARVIS voice.",
    }


_COMMON_ACK_PHRASES = (
    "Opening Google Chrome.",
    "Opening Firefox.",
    "Volume up.",
    "Volume down.",
    "Muted.",
    "Unmuted.",
    "Paused.",
    "Next track.",
)


def prewarm_common_phrases(profile_id: str = "jarvis") -> int:
    """Pre-synthesize common fast-path voice acks into the LRU WAV cache."""
    if _get_kokoro() is None:
        return 0
    warmed = 0
    for phrase in _COMMON_ACK_PHRASES:
        try:
            _, meta = synthesize_wav_sync(phrase, profile_id=profile_id)
            if meta.get("engine_tier") == "neural":
                warmed += 1
        except Exception:
            break
    return warmed


async def download_kokoro_pack() -> Dict[str, Any]:
    """Download Kokoro-82M int8 ONNX + voices binary with atomic temp files."""
    if is_neural_pack_installed():
        _download_state.update({
            "status": "ready",
            "progress_pct": 100.0,
            "current_file": "",
            "error": None,
        })
        return get_neural_tts_status()

    if _download_lock.locked():
        return get_neural_tts_status()

    async with _download_lock:
        os.makedirs(MODEL_DIR, exist_ok=True)
        files = [
            ("voices-v1.0.bin", VOICES_URL, VOICES_FILE, os.environ.get("AEGIS_KOKORO_VOICES_SHA256", "").strip().lower()),
            ("kokoro-v1.0.int8.onnx", MODEL_URL, MODEL_FILE, os.environ.get("AEGIS_KOKORO_MODEL_SHA256", "").strip().lower()),
        ]
        require_checksum = os.environ.get("AEGIS_REQUIRE_MODEL_CHECKSUM", "").strip() in ("1", "true", "yes")
        _download_state.update({
            "status": "downloading",
            "progress_pct": 0.0,
            "bytes_downloaded": 0,
            "total_bytes": 120_000_000,
            "error": None,
        })
        try:
            done_bytes = 0
            async with httpx.AsyncClient(follow_redirects=True, timeout=180.0) as client:
                for idx, (label, url, dest, expected_sha256) in enumerate(files):
                    if os.path.exists(dest) and os.path.getsize(dest) > 100_000:
                        done_bytes += os.path.getsize(dest)
                        continue
                    if require_checksum and not expected_sha256:
                        raise RuntimeError(
                            f"Checksum verification required for {label} (AEGIS_REQUIRE_MODEL_CHECKSUM=1), but no SHA-256 provided."
                        )
                    _download_state["current_file"] = label
                    tmp_dest = dest + ".part"
                    digest = hashlib.sha256()
                    async with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        cl = int(resp.headers.get("content-length") or 0)
                        if cl > 0 and idx == 1:
                            _download_state["total_bytes"] = done_bytes + cl
                        with open(tmp_dest, "wb") as f:
                            async for chunk in resp.aiter_bytes(chunk_size=131072):
                                f.write(chunk)
                                digest.update(chunk)
                                done_bytes += len(chunk)
                                total = max(_download_state["total_bytes"], done_bytes, 1)
                                _download_state["bytes_downloaded"] = done_bytes
                                _download_state["progress_pct"] = round(
                                    min(99.0, (done_bytes / float(total)) * 100.0), 1
                                )
                    actual_sha256 = digest.hexdigest().lower()
                    if expected_sha256 and actual_sha256 != expected_sha256:
                        try:
                            os.unlink(tmp_dest)
                        except OSError:
                            pass
                        raise RuntimeError(
                            f"SHA-256 mismatch for {label}: expected {expected_sha256}, got {actual_sha256}"
                        )
                    os.replace(tmp_dest, dest)

            reset_kokoro_cache()
            _download_state.update({
                "status": "ready",
                "progress_pct": 100.0,
                "current_file": "",
                "error": None,
            })
        except Exception as exc:
            _download_state.update({
                "status": "error",
                "current_file": "",
                "error": str(exc),
            })
        return get_neural_tts_status()

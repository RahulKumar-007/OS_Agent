"""
Voice & Audio Intelligence routes (STT, TTS, upload transcription,
Companion Neural Voice TTS, Custom Wake-Word Enrollment, and Audio Streaming).
"""
import asyncio
from collections import deque
import json
import os
import shutil
import tempfile
from datetime import datetime
from typing import List, Optional

import numpy as np
from fastapi import APIRouter, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from pydantic import BaseModel

from api.deps import deps
from auth import extract_token_from_websocket, is_auth_enabled, verify_token
from database.models import get_setting, set_setting
from tools.base import registry
from voice.neural_tts import (
    download_kokoro_pack,
    get_neural_tts_status,
    prewarm_common_phrases,
    split_sentences,
    synthesize_wav_sync,
)
from voice.wake_word import (
    DEFAULT_WHISPER_MODEL,
    SAMPLE_RATE,
    decode_wav_to_float32,
    transcribe_pcm_sync,
    wake_word_manager,
    warmup_whisper_sync,
)

DEFAULT_COMMAND_PROMPT = (
    "Google Chrome, Firefox, VS Code, Terminal, Calculator, Files, Settings, YouTube, "
    "open, close, launch, search, summarize, report, approve, confirm, cancel, stop, undo."
)

router = APIRouter()

UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MiB


def _check_policy(action: str, paths: List[str]):
    valid_paths = [p.strip() for p in paths if isinstance(p, str) and p.strip()]
    if deps.policy_engine:
        if not valid_paths:
            raise HTTPException(status_code=403, detail="Policy denied: no valid path provided")
        res = deps.policy_engine.validate_action(action, valid_paths)
        if not res.get("allowed", False):
            raise HTTPException(status_code=403, detail=res.get("reason", "Policy denied"))


class VoiceTranscribeRequest(BaseModel):
    path: str
    model: Optional[str] = "base"
    language: Optional[str] = None
    save_to: Optional[str] = None


class VoiceBatchRequest(BaseModel):
    path: str
    model: Optional[str] = "base"
    language: Optional[str] = None
    recursive: Optional[bool] = False
    output_dir: Optional[str] = None


class TTSSpeakRequest(BaseModel):
    text: str
    rate: Optional[int] = 175
    volume: Optional[float] = 1.0
    voice: Optional[str] = ""


class TTSSaveRequest(BaseModel):
    text: str
    output: Optional[str] = None
    rate: Optional[int] = 175
    voice: Optional[str] = ""


class AudioLibRequest(BaseModel):
    path: str
    recursive: Optional[bool] = False
    include_video: Optional[bool] = True
    include_audio: Optional[bool] = True
    max_results: Optional[int] = 200


class AudioInfoRequest(BaseModel):
    path: str


@router.get("/api/voice/status")
async def voice_status():
    stt = {"available": False, "faster_whisper": False, "openai_whisper": False}
    try:
        import faster_whisper  # noqa: F401
        stt["available"] = True
        stt["faster_whisper"] = True
    except ImportError:
        pass
    if not stt["available"]:
        try:
            import whisper  # noqa: F401
            stt["available"] = True
            stt["openai_whisper"] = True
        except ImportError:
            pass

    tts = {
        "available": False,
        "pyttsx3": False,
        "espeak": bool(shutil.which("espeak") or shutil.which("espeak-ng")),
        "festival": bool(shutil.which("festival")),
    }
    try:
        import pyttsx3  # noqa: F401
        tts["pyttsx3"] = True
    except ImportError:
        pass
    tts["available"] = tts["pyttsx3"] or tts["espeak"] or tts["festival"]

    return {"stt": stt, "tts": tts}


@router.post("/api/voice/transcribe")
async def voice_transcribe(request: VoiceTranscribeRequest):
    _check_policy("read_file", [request.path])
    if request.save_to:
        _check_policy("create_file", [request.save_to])
    tool = registry.get("transcribe_audio")
    if not tool:
        raise HTTPException(status_code=503, detail="transcribe_audio tool not available")
    result = await tool.execute({
        "path": request.path,
        "model": request.model or "base",
        "language": request.language,
        "save_to": request.save_to,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/voice/transcribe-upload")
async def voice_transcribe_upload(
    file: UploadFile = File(...),
    model: str = "base",
    language: Optional[str] = None,
):
    """Stream uploaded audio/video file to disk in 1 MiB chunks and transcribe via Whisper."""
    tool = registry.get("transcribe_audio")
    if not tool:
        raise HTTPException(status_code=503, detail="transcribe_audio tool not available")

    suffix = os.path.splitext(file.filename or "audio")[1] or ".tmp"
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp_path = tmp.name
        while True:
            chunk = await file.read(UPLOAD_CHUNK_SIZE)
            if not chunk:
                break
            tmp.write(chunk)

    try:
        result = await tool.execute({
            "path": tmp_path,
            "model": model,
            "language": language or None,
        })
        if not result.success:
            raise HTTPException(status_code=400, detail=result.message)
        return result.data
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


@router.post("/api/voice/batch-transcribe")
async def voice_batch_transcribe(request: VoiceBatchRequest):
    _check_policy("read_file", [request.path])
    if request.output_dir:
        _check_policy("create_file", [request.output_dir])
    tool = registry.get("batch_transcribe")
    if not tool:
        raise HTTPException(status_code=503, detail="batch_transcribe tool not available")
    result = await tool.execute({
        "path": request.path,
        "model": request.model or "base",
        "language": request.language,
        "recursive": request.recursive,
        "output_dir": request.output_dir,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/voice/speak")
async def voice_speak(request: TTSSpeakRequest):
    tool = registry.get("text_to_speech")
    if not tool:
        raise HTTPException(status_code=503, detail="text_to_speech tool not available")
    result = await tool.execute({
        "text": request.text,
        "rate": request.rate or 175,
        "volume": request.volume if request.volume is not None else 1.0,
        "voice": request.voice or "",
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/voice/save-speech")
async def voice_save_speech(request: TTSSaveRequest):
    raw_output = (request.output or "").strip()
    if raw_output:
        output_path = os.path.expanduser(raw_output)
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = os.path.expanduser(f"~/Music/aegis_speech_{ts}.wav")
    _check_policy("create_file", [output_path])
    tool = registry.get("save_speech_to_file")
    if not tool:
        raise HTTPException(status_code=503, detail="save_speech_to_file tool not available")
    result = await tool.execute({
        "text": request.text,
        "output": output_path,
        "rate": request.rate or 175,
        "voice": request.voice or "",
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/voice/list-audio")
async def voice_list_audio(request: AudioLibRequest):
    _check_policy("browse_directory", [request.path])
    tool = registry.get("list_audio_files")
    if not tool:
        raise HTTPException(status_code=503, detail="list_audio_files tool not available")
    result = await tool.execute({
        "path": request.path,
        "recursive": request.recursive,
        "include_video": request.include_video,
        "include_audio": request.include_audio,
        "max_results": request.max_results,
    })
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


@router.post("/api/voice/audio-info")
async def voice_audio_info(request: AudioInfoRequest):
    _check_policy("read_file", [request.path])
    tool = registry.get("audio_info")
    if not tool:
        raise HTTPException(status_code=503, detail="audio_info tool not available")
    result = await tool.execute({"path": request.path})
    if not result.success:
        raise HTTPException(status_code=400, detail=result.message)
    return result.data


# ─── Companion Neural TTS, Config & Custom Wake-Word Routes ────────────────────

DEFAULT_COMPANION_CONFIG = {
    "activation_mode": "wake_word",  # "wake_word" | "ptt" | "continuous"
    "voice_profile": "jarvis",
    "speech_speed": 0.98,
    "dsp_preset": "jarvis_studio",
    "whisper_model": DEFAULT_WHISPER_MODEL,
    "voice_muted": False,
    "dnd": False,
    "auto_open_on_approval": False,
    "show_text_alerts": False,
    "auto_speak_completion": True,
    "follow_up_window_sec": 12,
    "approval_window_sec": 15,
    "chimes_enabled": True,
    "enabled_on_minimize": False,
}


class NeuralTTSRequest(BaseModel):
    text: str
    profile: Optional[str] = "jarvis"
    speed: Optional[float] = None
    dsp_preset: Optional[str] = None
    normalize: Optional[bool] = True


class CompanionConfigUpdate(BaseModel):
    activation_mode: Optional[str] = None
    voice_profile: Optional[str] = None
    speech_speed: Optional[float] = None
    dsp_preset: Optional[str] = None
    whisper_model: Optional[str] = None
    voice_muted: Optional[bool] = None
    dnd: Optional[bool] = None
    auto_open_on_approval: Optional[bool] = None
    show_text_alerts: Optional[bool] = None
    auto_speak_completion: Optional[bool] = None
    follow_up_window_sec: Optional[int] = None
    approval_window_sec: Optional[int] = None
    chimes_enabled: Optional[bool] = None
    enabled_on_minimize: Optional[bool] = None


class WakeWordSensitivityRequest(BaseModel):
    sensitivity: str


@router.get("/api/voice/companion/status")
async def companion_voice_status():
    cfg = await get_setting("companion_config", default={})
    merged = {**DEFAULT_COMPANION_CONFIG, **(cfg if isinstance(cfg, dict) else {})}
    return {
        "config": merged,
        "neural_tts": get_neural_tts_status(),
        "wake_word": wake_word_manager.get_status(),
    }


@router.get("/api/voice/companion/config")
async def get_companion_config():
    cfg = await get_setting("companion_config", default={})
    return {**DEFAULT_COMPANION_CONFIG, **(cfg if isinstance(cfg, dict) else {})}


@router.put("/api/voice/companion/config")
async def update_companion_config(update: CompanionConfigUpdate):
    current = await get_setting("companion_config", default={})
    merged = {**DEFAULT_COMPANION_CONFIG, **(current if isinstance(current, dict) else {})}
    for k, v in update.model_dump().items():
        if v is not None:
            merged[k] = v
    await set_setting("companion_config", merged)
    return merged


@router.post("/api/voice/warmup")
async def warmup_companion_voice(model: str = DEFAULT_WHISPER_MODEL):
    res = await asyncio.to_thread(warmup_whisper_sync, model)
    cfg = _load_companion_config()
    profile = cfg.get("voice_profile") or "jarvis"
    asyncio.create_task(asyncio.to_thread(prewarm_common_phrases, profile))
    return {"whisper": res, "neural_tts": get_neural_tts_status()}


@router.post("/api/voice/neural/download")
async def start_neural_pack_download():
    asyncio.create_task(download_kokoro_pack())
    await asyncio.sleep(0.05)
    return get_neural_tts_status()


@router.get("/api/voice/neural/status")
async def neural_pack_status():
    return get_neural_tts_status()


@router.post("/api/voice/tts-wav")
async def synthesize_tts_wav(request: NeuralTTSRequest):
    """Synthesize speech to WAV bytes using the specialized JARVIS neural voice engine."""
    wav_bytes, meta = await asyncio.to_thread(
        synthesize_wav_sync,
        request.text,
        request.profile or "jarvis",
        request.speed,
        request.dsp_preset,
        True if request.normalize is None else request.normalize,
    )
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-Voice-Engine": str(meta.get("engine", "")),
            "X-Voice-Tier": str(meta.get("engine_tier", "")),
            "X-Voice-Profile": str(meta.get("profile", "")),
            "X-Voice-Cache": str(meta.get("cache", "miss")),
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/voice/tts-chunks")
async def split_tts_chunks(request: NeuralTTSRequest):
    """Split response text into natural spoken sentence chunks for streaming playback."""
    return {"chunks": split_sentences(request.text)}


@router.post("/api/voice/transcribe-pcm")
async def transcribe_pcm_upload(
    file: UploadFile = File(...),
    model: str = DEFAULT_WHISPER_MODEL,
    hotwords: Optional[str] = None,
):
    """Fast in-memory WAV transcription using cached faster-whisper singleton."""
    raw = await file.read()
    try:
        pcm, _ = decode_wav_to_float32(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid WAV audio: {exc}")
    res = await asyncio.to_thread(
        transcribe_pcm_sync,
        pcm,
        model,
        "en",
        hotwords,
        None if hotwords else DEFAULT_COMMAND_PROMPT,
    )
    if not res.get("success"):
        raise HTTPException(status_code=400, detail=res.get("error", "Transcription failed"))
    return res


@router.get("/api/voice/wake-word/status")
async def wake_word_status():
    return wake_word_manager.get_status()


@router.post("/api/voice/wake-word/enroll")
async def wake_word_enroll(
    phrase: str = "hey aegis",
    sensitivity: str = "balanced",
    samples: List[UploadFile] = File(...),
    noise_sample: Optional[UploadFile] = File(None),
):
    """Enroll 2-6 recorded WAV samples for a personalized custom wake word."""
    pcm_list = []
    for s in samples:
        raw = await s.read()
        try:
            pcm, _ = decode_wav_to_float32(raw)
            pcm_list.append(pcm)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid WAV sample '{s.filename}': {exc}")

    noise_pcm = None
    if noise_sample is not None:
        try:
            noise_pcm, _ = decode_wav_to_float32(await noise_sample.read())
        except Exception:
            noise_pcm = None

    try:
        status = await asyncio.to_thread(
            wake_word_manager.enroll_samples,
            phrase,
            pcm_list,
            sensitivity,
            noise_pcm,
        )
        return status
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/voice/wake-word/test")
async def wake_word_test(sample: UploadFile = File(...)):
    """Test a recorded WAV sample against the enrolled wake word and return similarity metrics."""
    raw = await sample.read()
    try:
        pcm, _ = decode_wav_to_float32(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid WAV sample: {exc}")
    return await asyncio.to_thread(wake_word_manager.detect, pcm, True)


@router.post("/api/voice/wake-word/sensitivity")
async def wake_word_set_sensitivity(req: WakeWordSensitivityRequest):
    try:
        return wake_word_manager.set_sensitivity(req.sensitivity)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/api/voice/wake-word")
async def wake_word_delete():
    wake_word_manager.delete_profile()
    return wake_word_manager.get_status()


@router.websocket("/ws/companion-audio")
async def companion_audio_ws(websocket: WebSocket):
    """
    Real-time 16kHz Int16 PCM audio stream for Companion Mode:
      - mode="wake_armed": runs VAD + custom enrolled wake-word detection on speech bursts
      - mode="listening_command": buffers spoken command until 1.1s silence hangover -> Whisper STT
      - mode="idle": ignores incoming frames (echo guard / muted)
    """
    if is_auth_enabled() and not verify_token(extract_token_from_websocket(websocket)):
        await websocket.close(code=4401)
        return
    await websocket.accept()

    mode = "idle"  # idle | wake_armed | listening_command
    whisper_model = DEFAULT_WHISPER_MODEL
    speech_buf: List[np.ndarray] = []
    pre_roll: deque = deque(maxlen=10)  # ~350-420ms ring buffer to avoid clipping initial syllables
    in_speech = False
    silence_frames = 0
    max_speech_samples = SAMPLE_RATE * 14  # cap single utterance at 14s
    wake_max_samples = SAMPLE_RATE * 3.2   # cap wake-word burst at 3.2s

    def _current_noise_floor() -> float:
        st = wake_word_manager.get_status()
        prof = st.get("profile") or {}
        return float(prof.get("noise_floor", 0.008))

    try:
        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break

            if msg.get("text") is not None:
                try:
                    ctrl = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue
                ctype = ctrl.get("type")
                if ctype == "mode":
                    new_mode = ctrl.get("mode", "idle")
                    if ctrl.get("whisper_model"):
                        whisper_model = str(ctrl["whisper_model"])
                    should_flush = ctrl.get("flush", True) is not False
                    # Flush any pending command when explicitly stopping listening
                    if should_flush and mode == "listening_command" and new_mode == "idle" and speech_buf:
                        pcm = np.concatenate(speech_buf)
                        speech_buf.clear()
                        pre_roll.clear()
                        in_speech = False
                        silence_frames = 0
                        if pcm.size >= int(SAMPLE_RATE * 0.3):
                            tr = await asyncio.to_thread(
                                transcribe_pcm_sync,
                                pcm,
                                whisper_model,
                                "en",
                                None,
                                DEFAULT_COMMAND_PROMPT,
                            )
                            await websocket.send_json({
                                "type": "transcript_final",
                                "text": (tr.get("text") or "").strip(),
                                "duration_seconds": tr.get("duration_seconds", 0),
                            })
                    else:
                        speech_buf.clear()
                        pre_roll.clear()
                        in_speech = False
                        silence_frames = 0
                    mode = new_mode
                    await websocket.send_json({"type": "mode_ack", "mode": mode})
                elif ctype == "ping":
                    await websocket.send_json({"type": "pong"})
                continue

            raw_bytes = msg.get("bytes")
            if not raw_bytes or mode == "idle":
                continue

            chunk = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            if chunk.size == 0:
                continue

            rms = float(np.sqrt(np.mean(chunk ** 2)))
            thresh = max(0.010, _current_noise_floor() * 1.9)
            chunk_ms = (chunk.size / float(SAMPLE_RATE)) * 1000.0
            # Keep ~350ms of pre-roll frames before speech onset
            target_pre = max(3, min(14, int(350.0 / max(chunk_ms, 20.0))))
            if pre_roll.maxlen != target_pre:
                pre_roll = deque(pre_roll, maxlen=target_pre)
            hangover_limit = max(3, int((550 if mode == "wake_armed" else 1050) / max(chunk_ms, 20.0)))

            if rms >= thresh:
                if not in_speech:
                    in_speech = True
                    speech_buf.clear()
                    if pre_roll:
                        speech_buf.extend(pre_roll)
                        pre_roll.clear()
                speech_buf.append(chunk)
                silence_frames = 0
            elif in_speech:
                speech_buf.append(chunk)
                silence_frames += 1
            else:
                pre_roll.append(chunk)

            total_samples = sum(c.size for c in speech_buf)
            cap = wake_max_samples if mode == "wake_armed" else max_speech_samples
            ended = in_speech and (silence_frames >= hangover_limit or total_samples >= cap)

            if ended:
                pcm = np.concatenate(speech_buf)
                speech_buf.clear()
                pre_roll.clear()
                in_speech = False
                silence_frames = 0

                if pcm.size < int(SAMPLE_RATE * 0.25):
                    continue

                if mode == "wake_armed":
                    res = await asyncio.to_thread(wake_word_manager.detect, pcm, True)
                    if res.get("detected"):
                        mode = "listening_command"
                        await websocket.send_json({
                            "type": "wake_detected",
                            "phrase": res.get("phrase"),
                            "acoustic_score": res.get("acoustic_score"),
                            "phonetic_score": res.get("phonetic_score"),
                            "combined_score": res.get("combined_score"),
                            "transcript": res.get("transcript"),
                        })
                elif mode == "listening_command":
                    tr = await asyncio.to_thread(
                        transcribe_pcm_sync,
                        pcm,
                        whisper_model,
                        "en",
                        None,
                        DEFAULT_COMMAND_PROMPT,
                    )
                    text = (tr.get("text") or "").strip()
                    if text:
                        await websocket.send_json({
                            "type": "transcript_final",
                            "text": text,
                            "duration_seconds": tr.get("duration_seconds", 0),
                        })
                    else:
                        await websocket.send_json({"type": "speech_empty"})
    except WebSocketDisconnect:
        pass


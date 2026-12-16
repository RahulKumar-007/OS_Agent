"""
Unit tests for AEGIS Companion Mode:
  - Neural TTS normalization, sentence chunking, studio DSP, WAV synthesis
  - Custom Record-to-Enroll Wake Word acoustic matching & phonetic verification
  - EventHub WebSocket broadcast & initial_sync
  - FastAPI Companion Voice & static routes
"""
import asyncio
import io
import os
import shutil
import sys
import tempfile
import unittest
import wave

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import database.models as models
import voice.wake_word as ww_mod
from api.event_hub import EventHub
from voice.neural_tts import (
    apply_studio_dsp,
    normalize_for_speech,
    split_sentences,
    synthesize_wav_sync,
)


def _synth_speech_like_burst(freq_hz: float, duration_s: float = 0.8, sr: int = 16000) -> np.ndarray:
    """Create a deterministic modulated harmonic burst for acoustic DTW tests."""
    t = np.linspace(0.0, duration_s, int(sr * duration_s), dtype=np.float32)
    env = np.sin(np.pi * t / duration_s) ** 2
    sig = (
        0.5 * np.sin(2.0 * np.pi * freq_hz * t)
        + 0.25 * np.sin(2.0 * np.pi * (freq_hz * 2.1) * t)
        + 0.12 * np.sin(2.0 * np.pi * (freq_hz * 3.2) * t)
    )
    return (0.4 * env * sig).astype(np.float32)


class TestCompanionVoice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="aegis_cmp_test_")
        cls._orig_db = models.DB_PATH
        cls._orig_wake_dir = ww_mod.WAKE_DIR
        cls._orig_samples = ww_mod.SAMPLES_DIR
        cls._orig_prof = ww_mod.PROFILE_PATH
        cls._orig_tpl = ww_mod.TEMPLATES_PATH

        models.DB_PATH = os.path.join(cls.tmp, "agent.db")
        ww_mod.WAKE_DIR = os.path.join(cls.tmp, "wake_word")
        ww_mod.SAMPLES_DIR = os.path.join(ww_mod.WAKE_DIR, "samples")
        ww_mod.PROFILE_PATH = os.path.join(ww_mod.WAKE_DIR, "profile.json")
        ww_mod.TEMPLATES_PATH = os.path.join(ww_mod.WAKE_DIR, "templates.npz")
        asyncio.run(models.init_db())

    @classmethod
    def tearDownClass(cls):
        models.DB_PATH = cls._orig_db
        ww_mod.WAKE_DIR = cls._orig_wake_dir
        ww_mod.SAMPLES_DIR = cls._orig_samples
        ww_mod.PROFILE_PATH = cls._orig_prof
        ww_mod.TEMPLATES_PATH = cls._orig_tpl
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_speech_normalization_and_chunking(self):
        raw = "Check **`/home/geek69/Downloads/report.pdf`** (14.2 MB). Visit https://example.com for details. Done!"
        spoken = normalize_for_speech(raw)
        self.assertNotIn("**", spoken)
        self.assertNotIn("https://", spoken)
        self.assertIn("report.pdf in Downloads", spoken)
        self.assertIn("14.2 megabytes", spoken)

        chunks = split_sentences("First quick check. Second step completed cleanly. Everything is ready for your review.")
        self.assertGreaterEqual(len(chunks), 1)
        self.assertIn("First quick check.", chunks[0])

    def test_studio_dsp_and_wav_output(self):
        sr = 24000
        raw = 0.5 * np.sin(2 * np.pi * 220 * np.linspace(0, 0.3, int(sr * 0.3), dtype=np.float32))
        out = apply_studio_dsp(raw, sr, preset="jarvis_studio")
        self.assertEqual(out.shape, raw.shape)
        self.assertLessEqual(float(np.max(np.abs(out))), 0.98)

        wav_bytes, meta = synthesize_wav_sync("Systems operational.", profile_id="jarvis")
        self.assertTrue(wav_bytes.startswith(b"RIFF"))
        self.assertIn("profile", meta)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self.assertEqual(wf.getnchannels(), 1)
            self.assertGreater(wf.getnframes(), 0)

    def test_custom_wake_word_enroll_and_detect(self):
        mgr = ww_mod.WakeWordManager()
        s1 = _synth_speech_like_burst(240.0, 0.75)
        s2 = _synth_speech_like_burst(245.0, 0.78)
        s3 = _synth_speech_like_burst(238.0, 0.74)

        # Pad with leading/trailing silence like a real mic clip
        pad = np.zeros(3200, dtype=np.float32)
        samples = [np.concatenate([pad, s, pad]) for s in (s1, s2, s3)]

        # Patch transcribe_pcm_sync so test doesn't download Whisper weights in CI
        orig_tr = ww_mod.transcribe_pcm_sync
        ww_mod.transcribe_pcm_sync = lambda pcm, **kw: {"success": True, "text": "hey jarvis", "duration_seconds": 0.8}
        try:
            st = mgr.enroll_samples("hey jarvis", samples, sensitivity="balanced")
            self.assertTrue(st["enrolled"])
            self.assertEqual(st["template_count"], 3)
            self.assertGreaterEqual(st["profile"]["consistency"], 0.75)

            # Matching acoustic + phonetic sample should detect
            match_res = mgr.detect(np.concatenate([pad, _synth_speech_like_burst(242.0, 0.76), pad]), verify_phonetic=True)
            self.assertTrue(match_res["detected"])
            self.assertGreater(match_res["acoustic_score"], 0.7)

            # Completely different frequency/cadence should NOT detect
            ww_mod.transcribe_pcm_sync = lambda pcm, **kw: {"success": True, "text": "open browser", "duration_seconds": 0.8}
            miss_res = mgr.detect(np.concatenate([pad, _synth_speech_like_burst(920.0, 0.45), pad]), verify_phonetic=True)
            self.assertFalse(miss_res["detected"])
        finally:
            ww_mod.transcribe_pcm_sync = orig_tr

    def test_event_hub_broadcast_and_sync(self):
        class FakeWs:
            def __init__(self, fail=False):
                self.sent = []
                self.fail = fail

            async def send_json(self, payload):
                if self.fail:
                    raise RuntimeError("closed")
                self.sent.append(payload)

        async def _run():
            hub = EventHub()
            ws_main = FakeWs()
            ws_comp = FakeWs()
            ws_dead = FakeWs(fail=True)

            await hub.connect(ws_main, "main")
            await hub.connect(ws_comp, "companion")
            await hub.connect(ws_dead, "web")
            self.assertEqual(hub.client_count, 3)

            await hub.emit_permission_required(
                "task-123",
                "conv-1",
                {"goal": "Delete temp", "max_risk_tier": "destructive", "has_destructive_steps": True, "steps": [{}]},
                "Say confirm delete",
            )
            self.assertEqual(len(ws_main.sent), 1)
            self.assertEqual(len(ws_comp.sent), 1)
            self.assertEqual(ws_comp.sent[0]["type"], "permission_required")
            self.assertEqual(hub.client_count, 2)  # dead socket pruned

            sync = await hub.build_initial_sync()
            self.assertEqual(sync["type"], "initial_sync")

        asyncio.run(_run())

    def test_companion_http_routes_and_static_assets(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from fastapi.responses import FileResponse
        from api.voice_routes import router as voice_router

        app = FastAPI()
        app.include_router(voice_router)
        frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend"))

        @app.get("/companion.html")
        async def _c_html():
            return FileResponse(os.path.join(frontend_dir, "companion.html"))

        @app.get("/shared-client.js")
        async def _s_js():
            return FileResponse(os.path.join(frontend_dir, "shared-client.js"))

        client = TestClient(app)

        r_html = client.get("/companion.html")
        self.assertEqual(r_html.status_code, 200)
        self.assertIn("NetRunner Companion", r_html.text)

        r_js = client.get("/shared-client.js")
        self.assertEqual(r_js.status_code, 200)
        self.assertIn("NeuralVoicePlayer", r_js.text)

        r_st = client.get("/api/voice/companion/status")
        self.assertEqual(r_st.status_code, 200)
        body = r_st.json()
        self.assertIn("config", body)
        self.assertIn("neural_tts", body)
        self.assertIn("wake_word", body)

        r_cfg = client.put(
            "/api/voice/companion/config",
            json={"voice_profile": "alfred", "activation_mode": "wake_word"},
        )
        self.assertEqual(r_cfg.status_code, 200)
        self.assertEqual(r_cfg.json()["voice_profile"], "alfred")

        r_tts = client.post(
            "/api/voice/tts-wav",
            json={"text": "Systems online.", "profile": "jarvis"},
        )
        self.assertEqual(r_tts.status_code, 200)
        self.assertEqual(r_tts.headers["content-type"], "audio/wav")
        self.assertTrue(r_tts.content.startswith(b"RIFF"))


if __name__ == "__main__":
    unittest.main()

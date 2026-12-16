"""Unit tests for Six-Clock Latency Telemetry and Doctor diagnostic."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from desktop.doctor import (  # noqa: E402
    CheckResult,
    DoctorReport,
    check_atspi,
    check_lm_studio,
    check_permissions,
    check_x11,
    main as doctor_main,
    run_doctor,
)
from desktop.telemetry import (  # noqa: E402
    SIX_CLOCKS,
    SixClockTimer,
    TelemetryLogger,
    TelemetryRecord,
    main as telemetry_main,
)


class TestTelemetry(unittest.TestCase):
    def test_six_clocks_constant(self):
        self.assertEqual(
            SIX_CLOCKS,
            ("observation", "transport", "inference", "dispatch", "app_response", "feedback"),
        )

    def test_timer_and_jsonl_logging(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "telemetry.jsonl"
            logger = TelemetryLogger(log_path=log_path)

            timer = SixClockTimer(run_id="run-1", step_id="step-1", mode="bench")
            timer.record("observation", 10.5)
            timer.record("transport", 2.0)
            timer.record("inference", 120.0)
            timer.record("dispatch", 5.5)
            timer.record("app_response", 30.0)
            with timer.measure("feedback"):
                pass

            record = timer.finalize(success=True, metadata={"action": "click"})
            self.assertIsInstance(record, TelemetryRecord)
            self.assertGreaterEqual(record.total_ms, 168.0)

            logger.log(record)
            logger.log({
                "run_id": "run-2",
                "step_id": "step-1",
                "mode": "replay",
                "clocks": {"observation": 5.0, "inference": 50.0},
                "success": False,
            })

            all_records = logger.read_records()
            self.assertEqual(len(all_records), 2)

            bench_records = logger.read_records(mode="bench")
            self.assertEqual(len(bench_records), 1)
            self.assertEqual(bench_records[0]["run_id"], "run-1")

            summary = logger.summarize()
            self.assertEqual(summary["count"], 2)
            self.assertEqual(summary["success_rate"], 0.5)
            self.assertEqual(summary["clocks"]["inference"]["min"], 50.0)
            self.assertEqual(summary["clocks"]["inference"]["max"], 120.0)

    def test_timer_unknown_clock_raises(self):
        timer = SixClockTimer(run_id="r1")
        with self.assertRaises(ValueError):
            timer.record("invalid_clock", 1.0)

    def test_telemetry_cli(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = Path(tmpdir) / "cli.jsonl"
            logger = TelemetryLogger(log_path=log_path)
            logger.log({"run_id": "cli-1", "mode": "bench", "clocks": {"observation": 12.0}})

            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = telemetry_main(["summary", "--path", str(log_path)])
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertEqual(data["count"], 1)


class TestDoctor(unittest.TestCase):
    def test_check_x11_missing_display_wayland(self):
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"}, clear=True):
            res = check_x11()
            self.assertEqual(res.status, "fail")
            self.assertIn("Wayland", res.summary)

    def test_check_x11_ok(self):
        with (
            patch.dict(os.environ, {"DISPLAY": ":0"}, clear=True),
            patch("desktop.doctor.importlib.util.find_spec", return_value=object()),
            patch("desktop.doctor.shutil.which", return_value=None),
        ):
            res = check_x11()
            self.assertEqual(res.status, "ok")

    def test_check_atspi_missing_bindings(self):
        with patch("desktop.doctor.importlib.util.find_spec", return_value=None):
            res = check_atspi()
            self.assertEqual(res.status, "warn")

    def test_check_lm_studio_ok(self):
        mock_resp = MagicMock()
        mock_resp.status = 200
        mock_resp.read.return_value = json.dumps({"data": [{"id": "qwen-4b"}]}).encode("utf-8")
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_resp
        mock_cm.__exit__.return_value = False

        with patch("desktop.doctor.urllib.request.urlopen", return_value=mock_cm):
            res = check_lm_studio("http://127.0.0.1:1234/v1")
            self.assertEqual(res.status, "ok")
            self.assertIn("1 model(s) loaded", res.summary)

    def test_check_permissions_ok(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = check_permissions(telemetry_dir=Path(tmpdir) / "telemetry")
            self.assertEqual(res.status, "ok")

    def test_run_doctor_and_cli(self):
        ok_check = CheckResult(name="x11", status="ok", summary="ok")
        with (
            patch("desktop.doctor.check_x11", return_value=ok_check),
            patch("desktop.doctor.check_atspi", return_value=CheckResult(name="atspi", status="ok", summary="ok")),
            patch("desktop.doctor.check_lm_studio", return_value=CheckResult(name="lm_studio", status="ok", summary="ok")),
            patch("desktop.doctor.check_permissions", return_value=CheckResult(name="permissions", status="ok", summary="ok")),
        ):
            report = run_doctor()
            self.assertIsInstance(report, DoctorReport)
            self.assertEqual(report.overall_status, "ok")
            self.assertIn("[OK] x11: ok", report.format_plain_english())

            buf = io.StringIO()
            with patch("sys.stdout", buf):
                rc = doctor_main(["--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["overall_status"], "ok")


if __name__ == "__main__":
    unittest.main()

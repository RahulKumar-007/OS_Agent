"""Tests for the 10-scenario daily Linux laptop benchmark suite."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.benchmarks.daily_scenarios import (
    DAILY_SCENARIOS,
    format_timing_table,
    main,
    run_benchmark,
)
from backend.desktop.telemetry import SIX_CLOCKS


class TestDailyBenchmarkPrep(unittest.TestCase):
    def test_ten_progressive_scenarios(self) -> None:
        self.assertEqual(len(DAILY_SCENARIOS), 10)
        complexities = [s.complexity for s in DAILY_SCENARIOS]
        self.assertEqual(complexities, list(range(1, 11)))
        ids = [s.scenario_id for s in DAILY_SCENARIOS]
        self.assertEqual(len(set(ids)), 10)

        all_steps = [st for sc in DAILY_SCENARIOS for st in sc.steps]
        self.assertTrue(any(st.is_redirection for st in all_steps))
        self.assertTrue(any(st.requires_confirmation for st in all_steps))
        for st in all_steps:
            self.assertTrue(st.voice_chunk.strip())
            self.assertTrue(st.target_app.strip())

    def test_offline_benchmark_and_jsonl_telemetry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = Path(tmpdir) / "bench.jsonl"
            results = run_benchmark(mode="offline", report_path=report_path, run_id="test-run")

            expected_steps = sum(len(s.steps) for s in DAILY_SCENARIOS)
            self.assertEqual(len(results), expected_steps)
            self.assertTrue(all(r.success for r in results))

            for r in results:
                for clock in SIX_CLOCKS:
                    self.assertIn(clock, r.clocks)
                self.assertGreater(r.total_ms, 0.0)

            self.assertTrue(report_path.exists())
            lines = report_path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), expected_steps)
            first = json.loads(lines[0])
            self.assertEqual(first["run_id"], "test-run")
            self.assertEqual(first["mode"], "offline")
            for clock in SIX_CLOCKS:
                self.assertIn(clock, first["clocks"])

            table = format_timing_table(results)
            self.assertIn("S01-1", table)
            self.assertIn("S10-4", table)
            self.assertIn("PASS", table)

    def test_cli_offline_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = Path(tmpdir) / "cli_bench.jsonl"
            rc = main(["--offline", "--report", str(report_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(report_path.exists())

    def test_live_mode_handles_unreachable_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            report_path = Path(tmpdir) / "live_bench.jsonl"
            with patch(
                "backend.benchmarks.daily_scenarios.urllib.request.urlopen",
                side_effect=urllib.error.URLError("connection refused"),
            ):
                results = run_benchmark(
                    mode="live",
                    scenarios=(DAILY_SCENARIOS[0],),
                    report_path=report_path,
                    endpoint="http://localhost:1234/v1/chat/completions",
                )
            self.assertEqual(len(results), len(DAILY_SCENARIOS[0].steps))
            self.assertFalse(any(r.success for r in results))
            self.assertTrue(all(r.notes.startswith("live-error:") for r in results))


if __name__ == "__main__":
    unittest.main()

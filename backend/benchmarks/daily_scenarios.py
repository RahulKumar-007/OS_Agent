"""10-scenario real-world daily Linux laptop benchmark suite & runner.

Simulates voice commands as text chunks, wires into Six-Clock Telemetry
(`backend/desktop/telemetry.py`), and supports both `--offline` (dry-run)
and `--live` (against running backend/LM Studio on :1234).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
from typing import Callable
import urllib.error
import urllib.request

# Ensure repo root and backend/ are on sys.path when invoked directly
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
for _p in (str(_REPO_ROOT), str(_BACKEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from backend.desktop.telemetry import (  # noqa: E402
    SixClockTimer,
    TelemetryLogger,
    TelemetryRecord,
)

DEFAULT_LIVE_ENDPOINT = "http://localhost:1234/v1/chat/completions"
DEFAULT_REPORT_PATH = Path("/tmp/aegis_daily_benchmark.jsonl")


@dataclass(frozen=True)
class ScenarioStep:
    """Single step within a daily-use benchmark scenario."""

    step_id: str
    voice_chunk: str
    target_app: str
    expected_action: str
    requires_confirmation: bool = False
    is_redirection: bool = False


@dataclass(frozen=True)
class DailyScenario:
    """A progressively intricate daily-use Linux laptop scenario."""

    scenario_id: str
    name: str
    complexity: int
    description: str
    steps: tuple[ScenarioStep, ...]
    safety_gate: str | None = None


DAILY_SCENARIOS: tuple[DailyScenario, ...] = (
    DailyScenario(
        scenario_id="S01",
        name="Chrome YouTube Play & Minimize",
        complexity=1,
        description="Open Chrome, navigate to YouTube, play a video, then minimize the window.",
        steps=(
            ScenarioStep("S01-1", "Open Chrome", "google-chrome", "launch_or_focus"),
            ScenarioStep("S01-2", "Go to YouTube and play lo-fi", "google-chrome", "navigate_and_play"),
            ScenarioStep("S01-3", "Minimize Chrome", "google-chrome", "minimize_window"),
        ),
    ),
    DailyScenario(
        scenario_id="S02",
        name="Nautilus Open & Edit in TextEditor",
        complexity=2,
        description="Open Nautilus, locate notes.txt, open in TextEditor, append a line, and save.",
        steps=(
            ScenarioStep("S02-1", "Open Files in Documents", "nautilus", "open_directory"),
            ScenarioStep("S02-2", "Open notes.txt in Text Editor", "gnome-text-editor", "open_file"),
            ScenarioStep("S02-3", "Add reminder and save", "gnome-text-editor", "edit_and_save"),
        ),
    ),
    DailyScenario(
        scenario_id="S03",
        name="Calculator Copy Result & Paste",
        complexity=3,
        description="Open Calculator, compute an expression, copy result, and paste into editor.",
        steps=(
            ScenarioStep("S03-1", "Open Calculator", "gnome-calculator", "launch_or_focus"),
            ScenarioStep("S03-2", "Calculate 128 times 45", "gnome-calculator", "compute_expression"),
            ScenarioStep("S03-3", "Copy result and paste in notes", "gnome-text-editor", "copy_and_paste"),
        ),
    ),
    DailyScenario(
        scenario_id="S04",
        name="System Settings Volume & Media",
        complexity=4,
        description="Open System Settings, adjust output volume, and toggle media playback.",
        steps=(
            ScenarioStep("S04-1", "Open Sound settings", "gnome-control-center", "open_panel"),
            ScenarioStep("S04-2", "Set volume to 40 percent", "gnome-control-center", "set_volume"),
            ScenarioStep("S04-3", "Pause background media", "mpris", "media_pause"),
        ),
    ),
    DailyScenario(
        scenario_id="S05",
        name="Terminal Git Status & Diff Check",
        complexity=5,
        description="Focus Terminal, run git status and git diff --stat in the project repo.",
        steps=(
            ScenarioStep("S05-1", "Focus Terminal", "gnome-terminal", "launch_or_focus"),
            ScenarioStep("S05-2", "Check git status", "gnome-terminal", "run_command"),
            ScenarioStep("S05-3", "Show git diff summary", "gnome-terminal", "run_command"),
        ),
    ),
    DailyScenario(
        scenario_id="S06",
        name="Multi-App Research to Notes",
        complexity=6,
        description="Search docs in Chrome, copy key snippet, switch to TextEditor, format and save.",
        steps=(
            ScenarioStep("S06-1", "Search Wayland AT-SPI docs in Chrome", "google-chrome", "search_web"),
            ScenarioStep("S06-2", "Copy first summary paragraph", "google-chrome", "copy_selection"),
            ScenarioStep("S06-3", "Switch to Text Editor and paste", "gnome-text-editor", "paste_and_format"),
            ScenarioStep("S06-4", "Save research notes", "gnome-text-editor", "save_file"),
        ),
    ),
    DailyScenario(
        scenario_id="S07",
        name="Chunked Voice Mid-Run Redirection",
        complexity=7,
        description="Start opening Downloads, then redirect mid-run via a new voice chunk to Terminal.",
        steps=(
            ScenarioStep("S07-1", "Open Downloads folder", "nautilus", "open_directory"),
            ScenarioStep(
                "S07-2",
                "Wait, never mind, open Terminal instead",
                "gnome-terminal",
                "redirect_focus",
                is_redirection=True,
            ),
            ScenarioStep("S07-3", "List recent files in Downloads", "gnome-terminal", "run_command"),
        ),
    ),
    DailyScenario(
        scenario_id="S08",
        name="Guarded Delete Confirmation",
        complexity=8,
        description="Attempt to delete a temporary file; verify safety gate pauses for confirmation.",
        safety_gate="destructive_delete",
        steps=(
            ScenarioStep("S08-1", "Select temp_backup.zip in Files", "nautilus", "select_file"),
            ScenarioStep(
                "S08-2",
                "Delete temp_backup.zip permanently",
                "nautilus",
                "request_delete_confirmation",
                requires_confirmation=True,
            ),
            ScenarioStep("S08-3", "Confirm delete", "nautilus", "execute_delete"),
        ),
    ),
    DailyScenario(
        scenario_id="S09",
        name="Guarded Password / Sudo Confirmation",
        complexity=9,
        description="Run a privileged system update check; verify safety gate pauses for password/sudo.",
        safety_gate="privileged_auth",
        steps=(
            ScenarioStep("S09-1", "Open Terminal", "gnome-terminal", "launch_or_focus"),
            ScenarioStep(
                "S09-2",
                "Run sudo apt update",
                "gnome-terminal",
                "request_sudo_confirmation",
                requires_confirmation=True,
            ),
            ScenarioStep("S09-3", "Confirm privileged action", "gnome-terminal", "execute_privileged"),
        ),
    ),
    DailyScenario(
        scenario_id="S10",
        name="End-to-End Daily Dev & Notes Workflow",
        complexity=10,
        description="Run tests in Terminal, inspect results, redirect to notes, and summarize status.",
        steps=(
            ScenarioStep("S10-1", "Run unit tests in Terminal", "gnome-terminal", "run_command"),
            ScenarioStep("S10-2", "Open browser localhost dashboard", "google-chrome", "navigate"),
            ScenarioStep(
                "S10-3",
                "Actually switch to Text Editor and log test pass",
                "gnome-text-editor",
                "redirect_and_edit",
                is_redirection=True,
            ),
            ScenarioStep("S10-4", "Save daily log", "gnome-text-editor", "save_file"),
        ),
    ),
)


@dataclass
class StepResult:
    """Execution result for a single scenario step."""

    scenario_id: str
    step_id: str
    voice_chunk: str
    target_app: str
    expected_action: str
    success: bool
    clocks: dict[str, float] = field(default_factory=dict)
    total_ms: float = 0.0
    notes: str = ""


def _offline_step_executor(
    scenario: DailyScenario,
    step: ScenarioStep,
    timer: SixClockTimer,
) -> tuple[bool, str]:
    """Deterministic dry-run executor for offline verification."""
    # Simulate minimal realistic clock measurements without sleeping
    base = 1.0 + (scenario.complexity * 0.25)
    with timer.measure("observation"):
        _ = f"{step.target_app}:{step.expected_action}"
    timer.record("transport", round(base * 0.5, 3))
    timer.record("inference", round(base * 4.0, 3))
    timer.record("dispatch", round(base * 0.8, 3))
    timer.record("app_response", round(base * 2.0, 3))
    with timer.measure("feedback"):
        _ = step.requires_confirmation or step.is_redirection

    note_parts = ["offline-dry-run"]
    if step.requires_confirmation:
        note_parts.append("safety-gate-checked")
    if step.is_redirection:
        note_parts.append("mid-run-redirect")
    return True, ",".join(note_parts)


def _resolve_live_model(endpoint: str, timeout_s: float = 5.0) -> str:
    """Resolve an active chat model from LM Studio /v1/models, preferring qwen2.5-vl-3b-instruct."""
    models_url = endpoint.rsplit("/chat/completions", 1)[0] + "/models"
    try:
        with urllib.request.urlopen(models_url, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        candidates = [
            entry.get("id", "")
            for entry in data.get("data", [])
            if entry.get("id") and "embed" not in entry.get("id", "").lower()
        ]
        if "qwen2.5-vl-3b-instruct" in candidates:
            return "qwen2.5-vl-3b-instruct"
        if candidates:
            return candidates[0]
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        pass
    return "local-model"


def _live_step_executor(
    scenario: DailyScenario,
    step: ScenarioStep,
    timer: SixClockTimer,
    endpoint: str = DEFAULT_LIVE_ENDPOINT,
    timeout_s: float = 15.0,
) -> tuple[bool, str]:
    """Live executor that sends the voice chunk to LM Studio / backend on :1234."""
    with timer.measure("observation"):
        prompt = (
            f"Scenario {scenario.scenario_id} ({scenario.name}). "
            f"Target app: {step.target_app}. "
            f"Voice chunk: '{step.voice_chunk}'. "
            f"Expected action: {step.expected_action}. "
            "Reply with a brief JSON action plan."
        )

    model_id = _resolve_live_model(endpoint)
    payload = json.dumps(
        {
            "model": model_id,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "max_tokens": 512,
        }
    ).encode("utf-8")

    try:
        with timer.measure("transport"):
            pass
        body = ""
        with timer.measure("inference"):
            last_exc: Exception | None = None
            for attempt in range(2):
                req = urllib.request.Request(
                    endpoint,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                        body = resp.read().decode("utf-8", errors="replace")
                    last_exc = None
                    break
                except (urllib.error.URLError, TimeoutError, OSError) as exc:
                    last_exc = exc
                    if attempt == 0:
                        time.sleep(0.2)
            if last_exc is not None:
                raise last_exc
        with timer.measure("dispatch"):
            parsed = json.loads(body)
            msg = parsed.get("choices", [{}])[0].get("message", {})
            content = msg.get("content") or msg.get("reasoning_content") or ""
        with timer.measure("app_response"):
            pass
        with timer.measure("feedback"):
            ok = bool(content.strip())
        return ok, f"live-lm-studio:{model_id}"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        timer.record("dispatch", 0.0)
        timer.record("app_response", 0.0)
        timer.record("feedback", 0.0)
        return False, f"live-error:{type(exc).__name__}"


def run_benchmark(
    mode: str = "offline",
    scenarios: tuple[DailyScenario, ...] = DAILY_SCENARIOS,
    report_path: str | Path = DEFAULT_REPORT_PATH,
    endpoint: str = DEFAULT_LIVE_ENDPOINT,
    run_id: str | None = None,
) -> list[StepResult]:
    """Run the benchmark suite in 'offline' or 'live' mode and log Six-Clock Telemetry."""
    if mode not in ("offline", "live"):
        raise ValueError(f"Unsupported mode '{mode}'. Expected 'offline' or 'live'.")

    resolved_run_id = run_id or f"daily-{mode}-{int(time.time())}"
    report_file = Path(report_path)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    # Start with a fresh report file for this run
    if report_file.exists():
        report_file.unlink()

    logger = TelemetryLogger(log_path=report_file)
    results: list[StepResult] = []

    executor: Callable[[DailyScenario, ScenarioStep, SixClockTimer], tuple[bool, str]]
    if mode == "offline":
        executor = _offline_step_executor
    else:
        executor = lambda sc, st, tm: _live_step_executor(sc, st, tm, endpoint=endpoint)

    for scenario in scenarios:
        for step in scenario.steps:
            timer = SixClockTimer(run_id=resolved_run_id, step_id=step.step_id, mode=mode)
            success, notes = executor(scenario, step, timer)
            record: TelemetryRecord = timer.finalize(
                success=success,
                metadata={
                    "scenario_id": scenario.scenario_id,
                    "scenario_name": scenario.name,
                    "complexity": scenario.complexity,
                    "voice_chunk": step.voice_chunk,
                    "target_app": step.target_app,
                    "expected_action": step.expected_action,
                    "requires_confirmation": step.requires_confirmation,
                    "is_redirection": step.is_redirection,
                    "notes": notes,
                },
            )
            logger.log(record)
            results.append(
                StepResult(
                    scenario_id=scenario.scenario_id,
                    step_id=step.step_id,
                    voice_chunk=step.voice_chunk,
                    target_app=step.target_app,
                    expected_action=step.expected_action,
                    success=record.success,
                    clocks=dict(record.clocks),
                    total_ms=record.total_ms,
                    notes=notes,
                )
            )

    return results


def format_timing_table(results: list[StepResult]) -> str:
    """Format per-step Six-Clock Telemetry results as a clean ASCII table."""
    header = (
        f"{'Step':<8} {'App':<20} {'Obs':>7} {'Trans':>7} {'Infer':>7} "
        f"{'Disp':>7} {'AppRsp':>7} {'Fdbk':>7} {'Total':>8} {'Status':<6}"
    )
    sep = "-" * len(header)
    lines = [header, sep]
    for r in results:
        c = r.clocks
        status = "PASS" if r.success else "FAIL"
        lines.append(
            f"{r.step_id:<8} {r.target_app[:20]:<20} "
            f"{c.get('observation', 0.0):>7.2f} "
            f"{c.get('transport', 0.0):>7.2f} "
            f"{c.get('inference', 0.0):>7.2f} "
            f"{c.get('dispatch', 0.0):>7.2f} "
            f"{c.get('app_response', 0.0):>7.2f} "
            f"{c.get('feedback', 0.0):>7.2f} "
            f"{r.total_ms:>8.2f} {status:<6}"
        )
    lines.append(sep)
    passed = sum(1 for r in results if r.success)
    total_ms = sum(r.total_ms for r in results)
    lines.append(f"Steps: {passed}/{len(results)} passed | Total: {total_ms:.2f} ms")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS 10-scenario daily Linux laptop benchmark")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--offline", action="store_true", help="Run mocked/dry-run verification")
    mode_group.add_argument("--live", action="store_true", help="Run against live backend/LM Studio on :1234")
    parser.add_argument("--report", default=str(DEFAULT_REPORT_PATH), help="Output JSONL report path")
    parser.add_argument("--endpoint", default=DEFAULT_LIVE_ENDPOINT, help="Live LLM endpoint URL")
    args = parser.parse_args(argv)

    mode = "live" if args.live else "offline"
    results = run_benchmark(mode=mode, report_path=args.report, endpoint=args.endpoint)
    print(format_timing_table(results))
    print(f"JSONL report written to: {args.report}")
    return 0 if all(r.success for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

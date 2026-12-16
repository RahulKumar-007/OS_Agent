"""
Six-Clock Latency Telemetry for AEGIS desktop automation (bench & replay).

Tracks the six latency clocks in milliseconds for each desktop action cycle:
  1. observation  - capturing screen / AT-SPI / state
  2. transport    - sending observation/prompt over IPC/HTTP
  3. inference    - LLM / vision model inference
  4. dispatch     - translating & dispatching input/tool action
  5. app_response - waiting for target application UI response
  6. feedback     - post-action verification / state readback
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Iterator

SIX_CLOCKS: tuple[str, ...] = (
    "observation",
    "transport",
    "inference",
    "dispatch",
    "app_response",
    "feedback",
)

DEFAULT_TELEMETRY_PATH = Path.home() / ".aegis" / "telemetry" / "six_clock.jsonl"


def _resolve_telemetry_path(log_path: str | Path | None = None) -> Path:
    if log_path is not None:
        return Path(log_path)
    env_path = os.environ.get("AEGIS_TELEMETRY_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_TELEMETRY_PATH


@dataclass
class TelemetryRecord:
    """Single six-clock latency telemetry entry."""

    run_id: str
    step_id: str = ""
    mode: str = "bench"
    clocks: dict[str, float] = field(default_factory=dict)
    total_ms: float = 0.0
    success: bool = True
    timestamp: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        normalized: dict[str, float] = {}
        for clock in SIX_CLOCKS:
            val = self.clocks.get(clock, 0.0)
            normalized[clock] = round(float(val), 3)
        self.clocks = normalized
        if self.total_ms <= 0.0:
            self.total_ms = round(sum(self.clocks.values()), 3)
        else:
            self.total_ms = round(float(self.total_ms), 3)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))


class SixClockTimer:
    """Helper to measure the six latency clocks for a single action step."""

    def __init__(self, run_id: str, step_id: str = "", mode: str = "bench") -> None:
        self.run_id = run_id
        self.step_id = step_id
        self.mode = mode
        self._starts: dict[str, float] = {}
        self._clocks: dict[str, float] = {clock: 0.0 for clock in SIX_CLOCKS}

    def start(self, clock: str) -> None:
        self._validate_clock(clock)
        self._starts[clock] = time.perf_counter()

    def stop(self, clock: str) -> float:
        self._validate_clock(clock)
        started = self._starts.pop(clock, None)
        if started is None:
            raise ValueError(f"Clock '{clock}' was not started")
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self._clocks[clock] = round(self._clocks[clock] + elapsed_ms, 3)
        return self._clocks[clock]

    def record(self, clock: str, duration_ms: float) -> None:
        self._validate_clock(clock)
        self._clocks[clock] = round(float(duration_ms), 3)

    @contextmanager
    def measure(self, clock: str) -> Iterator[None]:
        self.start(clock)
        try:
            yield
        finally:
            self.stop(clock)

    def finalize(
        self,
        success: bool = True,
        metadata: dict[str, Any] | None = None,
    ) -> TelemetryRecord:
        return TelemetryRecord(
            run_id=self.run_id,
            step_id=self.step_id,
            mode=self.mode,
            clocks=dict(self._clocks),
            success=success,
            metadata=dict(metadata or {}),
        )

    @staticmethod
    def _validate_clock(clock: str) -> None:
        if clock not in SIX_CLOCKS:
            raise ValueError(f"Unknown clock '{clock}'. Expected one of {SIX_CLOCKS}")


class TelemetryLogger:
    """Thread-safe JSONL logger and summarizer for six-clock telemetry."""

    def __init__(self, log_path: str | Path | None = None) -> None:
        self.log_path = _resolve_telemetry_path(log_path)
        self._lock = threading.Lock()

    def log(self, record: TelemetryRecord | dict[str, Any]) -> TelemetryRecord:
        if isinstance(record, dict):
            rec = TelemetryRecord(
                run_id=str(record.get("run_id", "")),
                step_id=str(record.get("step_id", "")),
                mode=str(record.get("mode", "bench")),
                clocks=dict(record.get("clocks", {})),
                total_ms=float(record.get("total_ms", 0.0)),
                success=bool(record.get("success", True)),
                timestamp=float(record.get("timestamp", time.time())),
                metadata=dict(record.get("metadata", {})),
            )
        else:
            rec = record

        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(rec.to_json() + "\n")
        return rec

    def read_records(
        self,
        limit: int | None = None,
        mode: str | None = None,
        run_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if not self.log_path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self._lock:
            with self.log_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if mode and item.get("mode") != mode:
                        continue
                    if run_id and item.get("run_id") != run_id:
                        continue
                    records.append(item)
        if limit is not None and limit > 0:
            return records[-limit:]
        return records

    def summarize(self, records: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        items = records if records is not None else self.read_records()
        if not items:
            return {
                "count": 0,
                "success_rate": 0.0,
                "clocks": {clock: {"min": 0.0, "avg": 0.0, "p95": 0.0, "max": 0.0} for clock in SIX_CLOCKS},
                "total_ms": {"min": 0.0, "avg": 0.0, "p95": 0.0, "max": 0.0},
            }

        successes = sum(1 for item in items if item.get("success", True))
        clock_stats: dict[str, dict[str, float]] = {}
        for clock in SIX_CLOCKS:
            vals = [float(item.get("clocks", {}).get(clock, 0.0)) for item in items]
            clock_stats[clock] = _compute_stats(vals)

        totals = [float(item.get("total_ms", 0.0)) for item in items]
        return {
            "count": len(items),
            "success_rate": round(successes / len(items), 4),
            "clocks": clock_stats,
            "total_ms": _compute_stats(totals),
        }

    def clear(self) -> None:
        with self._lock:
            if self.log_path.exists():
                self.log_path.unlink()


def _compute_stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {"min": 0.0, "avg": 0.0, "p95": 0.0, "max": 0.0}
    ordered = sorted(values)
    n = len(ordered)
    p95_idx = min(n - 1, max(0, int(0.95 * (n - 1))))
    return {
        "min": round(ordered[0], 3),
        "avg": round(sum(ordered) / n, 3),
        "p95": round(ordered[p95_idx], 3),
        "max": round(ordered[-1], 3),
    }


_default_logger: TelemetryLogger | None = None


def get_telemetry_logger(log_path: str | Path | None = None) -> TelemetryLogger:
    global _default_logger
    if log_path is not None:
        return TelemetryLogger(log_path=log_path)
    if _default_logger is None:
        _default_logger = TelemetryLogger()
    return _default_logger


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS Six-Clock Latency Telemetry CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sum = sub.add_parser("summary", help="Summarize six-clock telemetry JSONL")
    p_sum.add_argument("--path", default=None, help="Path to JSONL telemetry file")
    p_sum.add_argument("--mode", default=None, help="Filter by mode (bench/replay)")
    p_sum.add_argument("--run-id", default=None, help="Filter by run_id")

    p_tail = sub.add_parser("tail", help="Show recent telemetry records")
    p_tail.add_argument("--path", default=None, help="Path to JSONL telemetry file")
    p_tail.add_argument("-n", "--limit", type=int, default=10, help="Number of records")
    p_tail.add_argument("--mode", default=None, help="Filter by mode")

    args = parser.parse_args(argv)
    logger = get_telemetry_logger(args.path)

    if args.command == "summary":
        records = logger.read_records(mode=args.mode, run_id=args.run_id)
        print(json.dumps(logger.summarize(records), indent=2))
        return 0
    if args.command == "tail":
        records = logger.read_records(limit=args.limit, mode=args.mode)
        print(json.dumps(records, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

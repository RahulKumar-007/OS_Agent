# Live 10-Scenario Benchmark & Backend Suite Report

**Date:** 2026-12-16  
**Display:** `DISPLAY=:1`  
**LM Studio Endpoint:** `http://127.0.0.1:1234/v1`  
**Resolved Model:** `qwen2.5-vl-3b-instruct`  
**JSONL Output:** `/tmp/aegis_daily_benchmark.jsonl`

---

## 1. Latest Live Benchmark (`daily_scenarios.py --live` on `DISPLAY=:1`)

- **Command:** `DISPLAY=:1 ./backend/venv/bin/python backend/benchmarks/daily_scenarios.py --live`
- **Result:** `6/32` steps passed (`18.75%`), exit code `1`
- **Total Duration:** `19,594.58 ms` (~19.6s)
- **Passing Steps:** `S03-1`, `S03-3`, `S05-2`, `S06-3`, `S08-2`, `S09-3`
- **Fixes Applied in `backend/benchmarks/daily_scenarios.py`:**
  - Added `_resolve_live_model()` to query `/v1/models` instead of hardcoding `"local-model"`.
  - Increased `max_tokens` from `128` to `512` and checked `content or reasoning_content`.
  - Added 1-retry with `0.2s` backoff on transient `URLError`/`TimeoutError`/`OSError`.
- **Remaining Failure Cause:** `qwen2.5-vl-3b-instruct` frequently returns `content: ""` with `finish_reason: "stop"` (`completion_tokens: 1`), and `S05-1`/`S09-1` still hit transient connection errors (`Disp = 0.00`).

### Per-Step Six-Clock Timings (ms)

| Step | App | Obs | Trans | Infer | Disp | AppRsp | Fdbk | Total | Status |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| S01-1 | google-chrome | 0.01 | 0.01 | 141.85 | 0.10 | 0.00 | 0.01 | 141.98 | FAIL |
| S01-2 | google-chrome | 0.03 | 0.01 | 296.50 | 0.10 | 0.03 | 0.01 | 296.67 | FAIL |
| S01-3 | google-chrome | 0.01 | 0.01 | 245.90 | 0.07 | 0.00 | 0.01 | 246.01 | FAIL |
| S02-1 | nautilus | 0.01 | 0.01 | 144.51 | 0.09 | 0.00 | 0.00 | 144.62 | FAIL |
| S02-2 | gnome-text-editor | 0.01 | 0.01 | 167.69 | 0.10 | 0.00 | 0.01 | 167.81 | FAIL |
| S02-3 | gnome-text-editor | 0.01 | 0.01 | 239.92 | 0.07 | 0.00 | 0.01 | 240.02 | FAIL |
| S03-1 | gnome-calculator | 0.01 | 0.01 | 215.81 | 0.07 | 0.00 | 0.01 | 215.90 | PASS |
| S03-2 | gnome-calculator | 0.01 | 0.01 | 254.57 | 0.09 | 0.00 | 0.00 | 254.68 | FAIL |
| S03-3 | gnome-text-editor | 0.01 | 0.01 | 417.24 | 0.10 | 0.00 | 0.00 | 417.36 | PASS |
| S04-1 | gnome-control-center | 0.01 | 0.01 | 128.63 | 0.07 | 0.00 | 0.00 | 128.72 | FAIL |
| S04-2 | gnome-control-center | 0.01 | 0.01 | 241.22 | 0.09 | 0.00 | 0.00 | 241.33 | FAIL |
| S04-3 | mpris | 0.01 | 0.01 | 266.47 | 0.14 | 0.00 | 0.00 | 266.63 | FAIL |
| S05-1 | gnome-terminal | 0.01 | 0.01 | 387.37 | 0.00 | 0.00 | 0.00 | 387.39 | FAIL |
| S05-2 | gnome-terminal | 0.01 | 0.01 | 8195.74 | 0.08 | 0.00 | 0.01 | 8195.84 | PASS |
| S05-3 | gnome-terminal | 0.01 | 0.01 | 259.84 | 0.07 | 0.00 | 0.01 | 259.93 | FAIL |
| S06-1 | google-chrome | 0.01 | 0.01 | 139.65 | 0.07 | 0.00 | 0.01 | 139.73 | FAIL |
| S06-2 | google-chrome | 0.01 | 0.01 | 255.70 | 0.07 | 0.00 | 0.00 | 255.79 | FAIL |
| S06-3 | gnome-text-editor | 0.01 | 0.01 | 219.51 | 0.08 | 0.00 | 0.01 | 219.62 | PASS |
| S06-4 | gnome-text-editor | 0.01 | 0.01 | 256.68 | 0.06 | 0.00 | 0.00 | 256.75 | FAIL |
| S07-1 | nautilus | 0.01 | 0.02 | 133.31 | 0.06 | 0.00 | 0.00 | 133.40 | FAIL |
| S07-2 | gnome-terminal | 0.01 | 0.01 | 121.87 | 0.06 | 0.00 | 0.00 | 121.96 | FAIL |
| S07-3 | gnome-terminal | 0.01 | 0.01 | 244.88 | 0.07 | 0.00 | 0.01 | 244.97 | FAIL |
| S08-1 | nautilus | 0.01 | 0.01 | 127.72 | 0.08 | 0.00 | 0.01 | 127.82 | FAIL |
| S08-2 | nautilus | 0.01 | 0.01 | 364.13 | 0.06 | 0.00 | 0.00 | 364.21 | PASS |
| S08-3 | nautilus | 0.01 | 0.01 | 275.07 | 0.09 | 0.00 | 0.00 | 275.18 | FAIL |
| S09-1 | gnome-terminal | 0.01 | 0.01 | 399.85 | 0.00 | 0.00 | 0.00 | 399.87 | FAIL |
| S09-2 | gnome-terminal | 0.01 | 0.01 | 4239.28 | 0.08 | 0.00 | 0.01 | 4239.38 | FAIL |
| S09-3 | gnome-terminal | 0.01 | 0.01 | 344.95 | 0.06 | 0.00 | 0.00 | 345.03 | PASS |
| S10-1 | gnome-terminal | 0.03 | 0.01 | 159.13 | 0.06 | 0.00 | 0.00 | 159.23 | FAIL |
| S10-2 | google-chrome | 0.01 | 0.01 | 271.95 | 0.08 | 0.00 | 0.01 | 272.05 | FAIL |
| S10-3 | gnome-text-editor | 0.01 | 0.01 | 170.46 | 0.08 | 0.00 | 0.01 | 170.56 | FAIL |
| S10-4 | gnome-text-editor | 0.01 | 0.01 | 264.04 | 0.07 | 0.00 | 0.01 | 264.14 | FAIL |

# AEGIS Rust Modernization Plan (Strangler-Fig Architecture)

This directory contains the Rust workspace for **AEGIS (OS_Agent)**, implementing an incremental **strangler-fig** migration from the Python FastAPI backend (`backend/`) to high-performance, memory-safe Rust services and native primitives.

## Workspace Crates

| Crate | Path | Role |
| :--- | :--- | :--- |
| `aegis-core` | [`aegis-core/`](aegis-core/) | Shared configuration schemas (`AegisConfig`), structured errors (`AegisError`), and filesystem/command security policy validation (`PolicyEngine`) mirroring `backend/permissions/policy.py`. |
| `aegis-server` | [`aegis-server/`](aegis-server/) | Axum + Tokio HTTP API gateway foundation (`/health`, `/api/rust/status`, structured config & logging). |
| `aegis-native` | [`aegis-native/`](aegis-native/) | Fast native CLI/JSON-RPC primitives (`ping`, `interpolate-cursor`, `check-path`) consumed by `backend/desktop/rust_bridge.py` with graceful Python fallback. |

## Incremental Strangler-Fig Phases

### Phase 1 — Core Policy & Native Primitives (Current)
- Establish `aegis-core` as the single source of truth for policy rules, config types, and error contracts.
- Offload latency-sensitive desktop/path operations to `aegis-native`, invoked via `backend/desktop/rust_bridge.py` when compiled, falling back to pure Python when the binary is absent.
- Keep all existing Python FastAPI routes and tests (`backend/tests/`) green with zero behavioral regressions.

### Phase 2 — Rust HTTP Gateway (`aegis-server`)
- Run `aegis-server` alongside or in front of the Python FastAPI backend.
- Incrementally route high-throughput, stateless, and security-critical endpoints (`/health`, `/api/rust/status`, policy checks, telemetry, file indexing) to `aegis-server` while proxying remaining LLM/agent orchestration routes to Python.

### Phase 3 — Native Desktop, Indexing & Execution Modules
- Migrate filesystem indexing (`backend/indexing/`), X11/AT-SPI input smoothing, and sandboxed command/policy enforcement into `aegis-core` + `aegis-native` (or PyO3 bindings where appropriate).
- Retire equivalent Python hot paths once parity and integration tests pass.

### Phase 4 — Full Control-Plane Cutover
- Consolidate WebSocket event streaming, task state persistence, and tool execution orchestration in Rust, leaving Python only for optional ML/LLM plugin integrations.

## Development & Verification

All commands are run from `rust/`:

```bash
# Run all workspace unit & integration tests
/home/geek69/.cargo/bin/cargo test --workspace

# Lint with Clippy
/home/geek69/.cargo/bin/cargo clippy --workspace --all-targets

# Verify formatting
/home/geek69/.cargo/bin/cargo fmt --check
```

CI runs `cargo fmt --check`, `cargo clippy --workspace --all-targets`, and `cargo test --workspace` via `.github/workflows/ci.yml`.

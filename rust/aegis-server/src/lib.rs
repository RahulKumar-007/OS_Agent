//! `aegis-server` — Phase 2 Rust API gateway foundation for AEGIS OS Agent.
//!
//! Provides structured configuration, `tracing`-based logging, and an Axum HTTP
//! router exposing `/health` and `/api/rust/status`.

use std::{net::SocketAddr, sync::Arc, time::Instant};

use axum::{extract::State, http::StatusCode, routing::get, Json, Router};
use serde::Serialize;
use tracing_subscriber::{fmt, layer::SubscriberExt, util::SubscriberInitExt, EnvFilter};

/// Structured server configuration loaded from environment variables or defaults.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ServerConfig {
    /// Interface address to bind (e.g. `127.0.0.1` or `0.0.0.0`).
    pub host: String,
    /// TCP port to listen on.
    pub port: u16,
    /// Logging output format: `"json"` or `"pretty"`.
    pub log_format: LogFormat,
    /// Default tracing filter directive (e.g. `"info"`, `"aegis_server=debug"`).
    pub log_level: String,
    /// Deployment environment label (e.g. `"development"`, `"production"`).
    pub environment: String,
}

/// Supported structured logging formats.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum LogFormat {
    Json,
    Pretty,
}

impl LogFormat {
    /// Parse a log format string (case-insensitive), falling back to `Json`.
    pub fn parse(value: &str) -> Self {
        match value.trim().to_ascii_lowercase().as_str() {
            "pretty" | "text" | "compact" => Self::Pretty,
            _ => Self::Json,
        }
    }
}

impl Default for ServerConfig {
    fn default() -> Self {
        Self {
            host: "127.0.0.1".to_string(),
            port: 8787,
            log_format: LogFormat::Json,
            log_level: "info".to_string(),
            environment: "development".to_string(),
        }
    }
}

impl ServerConfig {
    /// Load configuration from `AEGIS_SERVER_*` environment variables with defaults.
    pub fn from_env() -> Self {
        let defaults = Self::default();
        let host = std::env::var("AEGIS_SERVER_HOST").unwrap_or(defaults.host);
        let port = std::env::var("AEGIS_SERVER_PORT")
            .ok()
            .and_then(|v| v.parse::<u16>().ok())
            .unwrap_or(defaults.port);
        let log_format = std::env::var("AEGIS_SERVER_LOG_FORMAT")
            .map(|v| LogFormat::parse(&v))
            .unwrap_or(defaults.log_format);
        let log_level = std::env::var("AEGIS_SERVER_LOG_LEVEL").unwrap_or(defaults.log_level);
        let environment = std::env::var("AEGIS_ENV").unwrap_or(defaults.environment);

        Self {
            host,
            port,
            log_format,
            log_level,
            environment,
        }
    }

    /// Parse `host` and `port` into a [`SocketAddr`].
    pub fn socket_addr(&self) -> Result<SocketAddr, std::net::AddrParseError> {
        format!("{}:{}", self.host, self.port).parse()
    }
}

/// Shared application state passed to Axum route handlers.
#[derive(Debug, Clone)]
pub struct AppState {
    pub config: Arc<ServerConfig>,
    pub started_at: Instant,
}

impl AppState {
    /// Create a new [`AppState`] with the given configuration.
    pub fn new(config: ServerConfig) -> Self {
        Self {
            config: Arc::new(config),
            started_at: Instant::now(),
        }
    }

    /// Elapsed uptime in whole seconds since [`AppState`] creation.
    pub fn uptime_secs(&self) -> u64 {
        self.started_at.elapsed().as_secs()
    }
}

/// Initialize global `tracing` subscriber according to [`ServerConfig`].
///
/// Safe to call multiple times (subsequent calls are no-ops).
pub fn init_tracing(config: &ServerConfig) {
    let env_filter = EnvFilter::try_from_default_env()
        .unwrap_or_else(|_| EnvFilter::new(config.log_level.clone()));

    let registry = tracing_subscriber::registry().with(env_filter);
    match config.log_format {
        LogFormat::Json => {
            let _ = registry.with(fmt::layer().json()).try_init();
        }
        LogFormat::Pretty => {
            let _ = registry.with(fmt::layer().compact()).try_init();
        }
    }
}

/// JSON payload returned by `GET /health`.
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct HealthResponse {
    pub status: &'static str,
    pub service: &'static str,
    pub version: &'static str,
    pub uptime_secs: u64,
}

/// Public configuration summary included in `GET /api/rust/status`.
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct StatusConfigSummary {
    pub host: String,
    pub port: u16,
    pub log_format: LogFormat,
    pub log_level: String,
    pub environment: String,
}

/// JSON payload returned by `GET /api/rust/status`.
#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct RustStatusResponse {
    pub gateway: &'static str,
    pub phase: u8,
    pub status: &'static str,
    pub version: &'static str,
    pub uptime_secs: u64,
    pub endpoints: Vec<&'static str>,
    pub config: StatusConfigSummary,
}

/// Build the Axum [`Router`] with all Phase 2 gateway routes.
pub fn build_router(state: AppState) -> Router {
    Router::new()
        .route("/health", get(health_handler))
        .route("/api/rust/status", get(rust_status_handler))
        .with_state(state)
}

async fn health_handler(State(state): State<AppState>) -> (StatusCode, Json<HealthResponse>) {
    tracing::debug!("handling /health request");
    (
        StatusCode::OK,
        Json(HealthResponse {
            status: "ok",
            service: env!("CARGO_PKG_NAME"),
            version: env!("CARGO_PKG_VERSION"),
            uptime_secs: state.uptime_secs(),
        }),
    )
}

async fn rust_status_handler(
    State(state): State<AppState>,
) -> (StatusCode, Json<RustStatusResponse>) {
    tracing::debug!("handling /api/rust/status request");
    let cfg = &state.config;
    (
        StatusCode::OK,
        Json(RustStatusResponse {
            gateway: env!("CARGO_PKG_NAME"),
            phase: 2,
            status: "ready",
            version: env!("CARGO_PKG_VERSION"),
            uptime_secs: state.uptime_secs(),
            endpoints: vec!["/health", "/api/rust/status"],
            config: StatusConfigSummary {
                host: cfg.host.clone(),
                port: cfg.port,
                log_format: cfg.log_format,
                log_level: cfg.log_level.clone(),
                environment: cfg.environment.clone(),
            },
        }),
    )
}

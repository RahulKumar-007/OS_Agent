use aegis_server::{build_router, init_tracing, AppState, LogFormat, ServerConfig};
use axum::{
    body::Body,
    http::{Request, StatusCode},
};
use http_body_util::BodyExt;
use serde_json::Value;
use tower::ServiceExt;

fn test_app() -> axum::Router {
    let config = ServerConfig {
        host: "127.0.0.1".to_string(),
        port: 8787,
        log_format: LogFormat::Json,
        log_level: "info".to_string(),
        environment: "test".to_string(),
    };
    init_tracing(&config);
    build_router(AppState::new(config))
}

#[tokio::test]
async fn health_endpoint_returns_ok_json() {
    let app = test_app();

    let response = app
        .oneshot(
            Request::builder()
                .uri("/health")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();

    assert_eq!(response.status(), StatusCode::OK);

    let body_bytes = response.into_body().collect().await.unwrap().to_bytes();
    let json: Value = serde_json::from_slice(&body_bytes).unwrap();

    assert_eq!(json["status"], "ok");
    assert_eq!(json["service"], "aegis-server");
    assert_eq!(json["version"], env!("CARGO_PKG_VERSION"));
    assert!(json["uptime_secs"].as_u64().is_some());
}

#[tokio::test]
async fn rust_status_endpoint_returns_gateway_metadata() {
    let app = test_app();

    let response = app
        .oneshot(
            Request::builder()
                .uri("/api/rust/status")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();

    assert_eq!(response.status(), StatusCode::OK);

    let body_bytes = response.into_body().collect().await.unwrap().to_bytes();
    let json: Value = serde_json::from_slice(&body_bytes).unwrap();

    assert_eq!(json["gateway"], "aegis-server");
    assert_eq!(json["phase"], 2);
    assert_eq!(json["status"], "ready");
    assert_eq!(json["version"], env!("CARGO_PKG_VERSION"));
    assert_eq!(json["config"]["host"], "127.0.0.1");
    assert_eq!(json["config"]["port"], 8787);
    assert_eq!(json["config"]["log_format"], "json");
    assert_eq!(json["config"]["log_level"], "info");
    assert_eq!(json["config"]["environment"], "test");

    let endpoints = json["endpoints"].as_array().unwrap();
    assert!(endpoints.iter().any(|e| e == "/health"));
    assert!(endpoints.iter().any(|e| e == "/api/rust/status"));
}

#[tokio::test]
async fn unknown_route_returns_not_found() {
    let app = test_app();

    let response = app
        .oneshot(
            Request::builder()
                .uri("/does-not-exist")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();

    assert_eq!(response.status(), StatusCode::NOT_FOUND);
}

#[test]
fn server_config_defaults_and_socket_addr() {
    let cfg = ServerConfig::default();
    assert_eq!(cfg.host, "127.0.0.1");
    assert_eq!(cfg.port, 8787);
    assert_eq!(cfg.log_format, LogFormat::Json);
    assert_eq!(cfg.log_level, "info");
    assert_eq!(cfg.environment, "development");
    assert_eq!(cfg.socket_addr().unwrap().to_string(), "127.0.0.1:8787");
}

#[test]
fn log_format_parsing_handles_variants() {
    assert_eq!(LogFormat::parse("pretty"), LogFormat::Pretty);
    assert_eq!(LogFormat::parse("COMPACT"), LogFormat::Pretty);
    assert_eq!(LogFormat::parse("text"), LogFormat::Pretty);
    assert_eq!(LogFormat::parse("json"), LogFormat::Json);
    assert_eq!(LogFormat::parse("unknown"), LogFormat::Json);
}

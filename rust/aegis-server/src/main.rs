//! Binary entry point for `aegis-server`.

use aegis_server::{build_router, init_tracing, AppState, ServerConfig};
use tokio::net::TcpListener;

#[tokio::main]
async fn main() {
    let config = ServerConfig::from_env();
    init_tracing(&config);

    let addr = config
        .socket_addr()
        .expect("invalid AEGIS_SERVER_HOST/PORT socket address");

    let state = AppState::new(config.clone());
    let app = build_router(state);

    let listener = TcpListener::bind(addr)
        .await
        .expect("failed to bind TCP listener");

    tracing::info!(
        service = env!("CARGO_PKG_NAME"),
        version = env!("CARGO_PKG_VERSION"),
        %addr,
        environment = %config.environment,
        "aegis-server listening"
    );

    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown_signal())
        .await
        .expect("aegis-server exited with error");
}

async fn shutdown_signal() {
    let _ = tokio::signal::ctrl_c().await;
    tracing::info!("shutdown signal received, stopping aegis-server");
}

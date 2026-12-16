use crate::cursor::{interpolate_cursor_path, DEFAULT_TICK_SEC};
use crate::path_check::check_path;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};

#[derive(Debug, Deserialize)]
pub struct RpcRequest {
    #[serde(default)]
    pub jsonrpc: Option<String>,
    #[serde(default)]
    pub id: Option<Value>,
    pub method: String,
    #[serde(default)]
    pub params: Value,
}

#[derive(Debug, Serialize)]
pub struct RpcResponse {
    pub jsonrpc: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<RpcError>,
}

#[derive(Debug, Serialize)]
pub struct RpcError {
    pub code: i32,
    pub message: String,
}

#[derive(Debug, Deserialize)]
struct InterpolateParams {
    start_x: f64,
    start_y: f64,
    end_x: f64,
    end_y: f64,
    #[serde(default = "default_speed")]
    speed: String,
    #[serde(default = "default_tick_sec")]
    tick_sec: f64,
}

fn default_speed() -> String {
    "fast".to_string()
}

fn default_tick_sec() -> f64 {
    DEFAULT_TICK_SEC
}

#[derive(Debug, Deserialize)]
struct CheckPathParams {
    path: String,
    #[serde(default)]
    allowed: Vec<String>,
    #[serde(default)]
    denied: Vec<String>,
}

pub fn ping_payload() -> Value {
    json!({
        "status": "ok",
        "service": "aegis-native",
        "version": env!("CARGO_PKG_VERSION"),
    })
}

pub fn handle_rpc_line(line: &str) -> RpcResponse {
    let req: RpcRequest = match serde_json::from_str(line) {
        Ok(r) => r,
        Err(err) => {
            return RpcResponse {
                jsonrpc: "2.0",
                id: None,
                result: None,
                error: Some(RpcError {
                    code: -32700,
                    message: format!("Parse error: {err}"),
                }),
            };
        }
    };

    let id = req.id.clone();
    match req.method.as_str() {
        "ping" => RpcResponse {
            jsonrpc: "2.0",
            id,
            result: Some(ping_payload()),
            error: None,
        },
        "interpolate-cursor" | "interpolate_cursor" => {
            match serde_json::from_value::<InterpolateParams>(req.params) {
                Ok(p) => {
                    let waypoints = interpolate_cursor_path(
                        p.start_x, p.start_y, p.end_x, p.end_y, &p.speed, p.tick_sec,
                    );
                    RpcResponse {
                        jsonrpc: "2.0",
                        id,
                        result: Some(json!({ "waypoints": waypoints })),
                        error: None,
                    }
                }
                Err(err) => RpcResponse {
                    jsonrpc: "2.0",
                    id,
                    result: None,
                    error: Some(RpcError {
                        code: -32602,
                        message: format!("Invalid params: {err}"),
                    }),
                },
            }
        }
        "check-path" | "check_path" => {
            match serde_json::from_value::<CheckPathParams>(req.params) {
                Ok(p) => {
                    let res = check_path(&p.path, &p.allowed, &p.denied);
                    RpcResponse {
                        jsonrpc: "2.0",
                        id,
                        result: Some(json!(res)),
                        error: None,
                    }
                }
                Err(err) => RpcResponse {
                    jsonrpc: "2.0",
                    id,
                    result: None,
                    error: Some(RpcError {
                        code: -32602,
                        message: format!("Invalid params: {err}"),
                    }),
                },
            }
        }
        other => RpcResponse {
            jsonrpc: "2.0",
            id,
            result: None,
            error: Some(RpcError {
                code: -32601,
                message: format!("Method not found: {other}"),
            }),
        },
    }
}

/// Serve newline-delimited JSON-RPC 2.0 requests from stdin to stdout.
pub fn serve_stdio() -> io::Result<()> {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = io::BufWriter::new(stdout.lock());

    for line_res in stdin.lock().lines() {
        let line = line_res?;
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let resp = handle_rpc_line(trimmed);
        serde_json::to_writer(&mut out, &resp)?;
        out.write_all(b"\n")?;
        out.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rpc_ping_and_interpolate_and_check_path() {
        let ping = handle_rpc_line(r#"{"jsonrpc":"2.0","id":1,"method":"ping"}"#);
        assert!(ping.error.is_none());
        assert_eq!(ping.result.unwrap()["status"], "ok");

        let interp = handle_rpc_line(
            r#"{"jsonrpc":"2.0","id":2,"method":"interpolate-cursor","params":{"start_x":0,"start_y":0,"end_x":100,"end_y":50,"speed":"instant"}}"#,
        );
        assert!(interp.error.is_none());
        let wps = interp.result.unwrap()["waypoints"]
            .as_array()
            .unwrap()
            .clone();
        assert_eq!(wps.len(), 1);
        assert_eq!(wps[0]["x"], 100);

        let chk = handle_rpc_line(
            r#"{"jsonrpc":"2.0","id":3,"method":"check-path","params":{"path":"/tmp","denied":["/etc"]}}"#,
        );
        assert!(chk.error.is_none());
        assert_eq!(chk.result.unwrap()["allowed"], true);
    }

    #[test]
    fn rpc_unknown_method_returns_error() {
        let resp = handle_rpc_line(r#"{"jsonrpc":"2.0","id":9,"method":"nope"}"#);
        assert!(resp.result.is_none());
        assert_eq!(resp.error.unwrap().code, -32601);
    }
}

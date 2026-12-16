use serde::{Deserialize, Serialize};
use thiserror::Error;

/// Structured error type shared across AEGIS Rust crates.
#[derive(Debug, Clone, PartialEq, Eq, Error, Serialize, Deserialize)]
#[serde(tag = "type", content = "details", rename_all = "snake_case")]
pub enum AegisError {
    #[error("policy denied path '{path}': {reason}")]
    PolicyDenied { path: String, reason: String },

    #[error("policy denied command '{command}': {reason}")]
    CommandDenied { command: String, reason: String },

    #[error("invalid configuration: {message}")]
    InvalidConfig { message: String },

    #[error("invalid path '{path}': {reason}")]
    InvalidPath { path: String, reason: String },

    #[error("I/O error: {message}")]
    IoError { message: String },

    #[error("serialization error: {message}")]
    SerializationError { message: String },
}

impl From<std::io::Error> for AegisError {
    fn from(err: std::io::Error) -> Self {
        Self::IoError {
            message: err.to_string(),
        }
    }
}

impl From<serde_json::Error> for AegisError {
    fn from(err: serde_json::Error) -> Self {
        Self::SerializationError {
            message: err.to_string(),
        }
    }
}

/// Convenience result alias for AEGIS operations.
pub type Result<T> = std::result::Result<T, AegisError>;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn error_serializes_with_tag() {
        let err = AegisError::PolicyDenied {
            path: "/etc/passwd".to_string(),
            reason: "denied zone".to_string(),
        };
        let json = serde_json::to_string(&err).expect("serialize error");
        assert!(json.contains("policy_denied"));
        assert!(json.contains("/etc/passwd"));
        let roundtrip: AegisError = serde_json::from_str(&json).expect("deserialize error");
        assert_eq!(roundtrip, err);
    }

    #[test]
    fn io_error_converts_cleanly() {
        let io_err = std::io::Error::new(std::io::ErrorKind::NotFound, "missing file");
        let aegis_err: AegisError = io_err.into();
        assert!(matches!(aegis_err, AegisError::IoError { .. }));
        assert!(aegis_err.to_string().contains("missing file"));
    }
}

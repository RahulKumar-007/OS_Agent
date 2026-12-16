//! Core shared types, configuration, and security policy engine for AEGIS.

pub mod config;
pub mod error;
pub mod policy;

pub use config::{AegisConfig, DatabaseConfig, FilesystemConfig, LlmConfig, ServerConfig};
pub use error::{AegisError, Result};
pub use policy::{
    ActionDecision, CommandDecision, PathDecision, PathDetail, PolicyEngine, RiskLevel,
};

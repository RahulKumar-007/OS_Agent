use serde::{Deserialize, Serialize};

use crate::error::{AegisError, Result};

/// LLM provider configuration mirroring `backend/config.yaml`.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct LlmConfig {
    pub provider: String,
    pub base_url: String,
    pub model: String,
    pub temperature: f32,
    pub max_tokens: u32,
    pub fast_model: String,
    pub vision_model: String,
}

impl Default for LlmConfig {
    fn default() -> Self {
        Self {
            provider: "lmstudio".to_string(),
            base_url: "http://127.0.0.1:1234/v1".to_string(),
            model: "qwen2.5-vl-3b-instruct".to_string(),
            temperature: 0.3,
            max_tokens: 4096,
            fast_model: "qwen2.5-vl-3b-instruct".to_string(),
            vision_model: "qwen2.5-vl-3b-instruct".to_string(),
        }
    }
}

/// Filesystem policy configuration mirroring `backend/config.yaml`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct FilesystemConfig {
    #[serde(default)]
    pub allowed_paths: Vec<String>,
    #[serde(default)]
    pub denied_paths: Vec<String>,
    #[serde(default)]
    pub read_only_paths: Vec<String>,
}

impl Default for FilesystemConfig {
    fn default() -> Self {
        Self {
            allowed_paths: vec!["~".to_string()],
            denied_paths: vec![
                "~/.*".to_string(),
                "/etc".to_string(),
                "/usr".to_string(),
                "/var".to_string(),
                "/boot".to_string(),
                "/sys".to_string(),
                "/proc".to_string(),
            ],
            read_only_paths: Vec::new(),
        }
    }
}

/// Database configuration mirroring `backend/config.yaml`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DatabaseConfig {
    pub path: String,
}

impl Default for DatabaseConfig {
    fn default() -> Self {
        Self {
            path: "./data/agent.db".to_string(),
        }
    }
}

/// HTTP server configuration mirroring `backend/config.yaml`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServerConfig {
    pub host: String,
    pub port: u16,
    pub auth_enabled: bool,
    #[serde(default)]
    pub cors_origins: Vec<String>,
}

impl Default for ServerConfig {
    fn default() -> Self {
        Self {
            host: "127.0.0.1".to_string(),
            port: 8000,
            auth_enabled: true,
            cors_origins: vec![
                "http://localhost:3000".to_string(),
                "http://localhost:3001".to_string(),
            ],
        }
    }
}

/// Top-level AEGIS configuration.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, Default)]
pub struct AegisConfig {
    #[serde(default)]
    pub llm: LlmConfig,
    #[serde(default)]
    pub filesystem: FilesystemConfig,
    #[serde(default)]
    pub database: DatabaseConfig,
    #[serde(default)]
    pub server: ServerConfig,
}

impl AegisConfig {
    /// Parse an `AegisConfig` from a JSON string, validating key fields.
    pub fn from_json_str(raw: &str) -> Result<Self> {
        let cfg: Self = serde_json::from_str(raw)?;
        cfg.validate()?;
        Ok(cfg)
    }

    /// Serialize to pretty-printed JSON.
    pub fn to_json_pretty(&self) -> Result<String> {
        Ok(serde_json::to_string_pretty(self)?)
    }

    /// Validate structural invariants of the configuration.
    pub fn validate(&self) -> Result<()> {
        if self.server.host.trim().is_empty() {
            return Err(AegisError::InvalidConfig {
                message: "server.host cannot be empty".to_string(),
            });
        }
        if self.server.port == 0 {
            return Err(AegisError::InvalidConfig {
                message: "server.port must be > 0".to_string(),
            });
        }
        if self.llm.max_tokens == 0 {
            return Err(AegisError::InvalidConfig {
                message: "llm.max_tokens must be > 0".to_string(),
            });
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_config_is_valid() {
        let cfg = AegisConfig::default();
        assert!(cfg.validate().is_ok());
        assert_eq!(cfg.server.port, 8000);
        assert!(cfg.filesystem.denied_paths.contains(&"/etc".to_string()));
    }

    #[test]
    fn json_roundtrip_preserves_config() {
        let cfg = AegisConfig::default();
        let json = cfg.to_json_pretty().expect("serialize");
        let parsed = AegisConfig::from_json_str(&json).expect("deserialize");
        assert_eq!(parsed, cfg);
    }

    #[test]
    fn invalid_port_rejected() {
        let mut cfg = AegisConfig::default();
        cfg.server.port = 0;
        let err = cfg.validate().unwrap_err();
        assert!(matches!(err, AegisError::InvalidConfig { .. }));
    }
}

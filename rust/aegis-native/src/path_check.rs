use serde::{Deserialize, Serialize};
use std::path::{Component, Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PathCheckResult {
    pub path: String,
    pub normalized: String,
    pub allowed: bool,
    pub exists: bool,
    pub is_dir: bool,
    pub is_file: bool,
    pub reason: String,
}

/// Lexically normalize a path (resolving `.` and `..`) without requiring it to exist.
pub fn normalize_lexical(path: &str) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in Path::new(path).components() {
        match comp {
            Component::Prefix(prefix) => out.push(prefix.as_os_str()),
            Component::RootDir => out.push(Component::RootDir.as_os_str()),
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.pop() {
                    out.push("..");
                }
            }
            Component::Normal(part) => out.push(part),
        }
    }
    if out.as_os_str().is_empty() {
        PathBuf::from(".")
    } else {
        out
    }
}

fn normalize_for_policy(raw: &str) -> String {
    let p = Path::new(raw);
    if let Ok(canon) = std::fs::canonicalize(p) {
        return canon.to_string_lossy().into_owned();
    }
    normalize_lexical(raw).to_string_lossy().into_owned()
}

fn glob_match(pattern: &str, text: &str) -> bool {
    let p: Vec<char> = pattern.chars().collect();
    let t: Vec<char> = text.chars().collect();
    let mut dp = vec![vec![false; t.len() + 1]; p.len() + 1];
    dp[0][0] = true;

    for i in 1..=p.len() {
        if p[i - 1] == '*' {
            dp[i][0] = dp[i - 1][0];
        }
    }

    for i in 1..=p.len() {
        for j in 1..=t.len() {
            dp[i][j] = match p[i - 1] {
                '*' => dp[i - 1][j] || dp[i][j - 1],
                '?' => dp[i - 1][j - 1],
                c => dp[i - 1][j - 1] && c == t[j - 1],
            };
        }
    }

    dp[p.len()][t.len()]
}

fn matches_rule(target: &str, rule: &str) -> bool {
    let norm_rule = if rule.contains('*') || rule.contains('?') {
        normalize_lexical(rule).to_string_lossy().into_owned()
    } else {
        normalize_for_policy(rule)
    };

    if norm_rule.contains('*') || norm_rule.contains('?') {
        return glob_match(&norm_rule, target);
    }

    if target == norm_rule {
        return true;
    }

    let prefix = if norm_rule.ends_with('/') {
        norm_rule
    } else {
        format!("{norm_rule}/")
    };
    target.starts_with(&prefix)
}

/// Validate a filesystem path against optional allow/deny rules and inspect metadata.
pub fn check_path(
    path: &str,
    allowed_rules: &[String],
    denied_rules: &[String],
) -> PathCheckResult {
    if path.trim().is_empty() {
        return PathCheckResult {
            path: path.to_string(),
            normalized: String::new(),
            allowed: false,
            exists: false,
            is_dir: false,
            is_file: false,
            reason: "empty path".to_string(),
        };
    }

    if path.contains('\0') {
        return PathCheckResult {
            path: path.to_string(),
            normalized: String::new(),
            allowed: false,
            exists: false,
            is_dir: false,
            is_file: false,
            reason: "null byte in path".to_string(),
        };
    }

    let normalized = normalize_for_policy(path);
    let meta = std::fs::metadata(&normalized).ok();
    let exists = meta.is_some();
    let is_dir = meta.as_ref().is_some_and(|m| m.is_dir());
    let is_file = meta.as_ref().is_some_and(|m| m.is_file());

    for rule in denied_rules {
        if !rule.trim().is_empty() && matches_rule(&normalized, rule) {
            return PathCheckResult {
                path: path.to_string(),
                normalized,
                allowed: false,
                exists,
                is_dir,
                is_file,
                reason: format!("matched denied rule: {rule}"),
            };
        }
    }

    if !allowed_rules.is_empty() {
        let matched = allowed_rules
            .iter()
            .any(|rule| !rule.trim().is_empty() && matches_rule(&normalized, rule));
        if !matched {
            return PathCheckResult {
                path: path.to_string(),
                normalized,
                allowed: false,
                exists,
                is_dir,
                is_file,
                reason: "not in allowed paths".to_string(),
            };
        }
    }

    PathCheckResult {
        path: path.to_string(),
        normalized,
        allowed: true,
        exists,
        is_dir,
        is_file,
        reason: "ok".to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_empty_and_null_byte_paths() {
        let empty = check_path("   ", &[], &[]);
        assert!(!empty.allowed);
        assert_eq!(empty.reason, "empty path");

        let null_p = check_path("/tmp/foo\0bar", &[], &[]);
        assert!(!null_p.allowed);
        assert_eq!(null_p.reason, "null byte in path");
    }

    #[test]
    fn enforces_deny_before_allow_and_prefix_boundaries() {
        let allowed = vec!["/tmp/aegis".to_string()];
        let denied = vec!["/tmp/aegis/secret".to_string(), "*.key".to_string()];

        let ok = check_path("/tmp/aegis/work/file.txt", &allowed, &denied);
        assert!(ok.allowed);

        let boundary = check_path("/tmp/aegis2/file.txt", &allowed, &denied);
        assert!(!boundary.allowed);

        let secret = check_path("/tmp/aegis/secret/token", &allowed, &denied);
        assert!(!secret.allowed);

        let glob_denied = check_path("/tmp/aegis/private.key", &allowed, &denied);
        assert!(!glob_denied.allowed);
    }

    #[test]
    fn detects_existing_directory() {
        let res = check_path("/tmp", &[], &[]);
        assert!(res.allowed);
        assert!(res.exists);
        assert!(res.is_dir);
    }
}

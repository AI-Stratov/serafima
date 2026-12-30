use std::path::{Path, PathBuf};

use serde::Deserialize;

pub const ENV_VAR: &str = "SERAFIMA_UI_CONFIG";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct UiConfigFile {
    server_id: String,
    url: String,
    fingerprint: String,
    token_file: String,
    data_dir: String,
    product_profile_id: String,
    #[serde(default)]
    text_protocol: crate::text::wire::TextProtocol,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UiConfig {
    pub server_id: String,
    pub url: String,
    pub fingerprint: String,
    pub token_file: PathBuf,
    pub data_dir: PathBuf,
    pub product_profile_id: String,
    pub text_protocol: crate::text::wire::TextProtocol,
}

impl UiConfig {
    pub fn load_for_tray(path: &Path) -> Result<UiConfig, String> {
        let file = Self::parse_file(path)?;
        Self::build(file)
    }

    fn parse_file(path: &Path) -> Result<UiConfigFile, String> {
        let raw = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        serde_json::from_str(&raw).map_err(|e| format!("{}: {e}", path.display()))
    }

    fn build(file: UiConfigFile) -> Result<UiConfig, String> {
        for (value, what) in [
            (&file.server_id, "server_id"),
            (&file.url, "url"),
            (&file.fingerprint, "fingerprint"),
            (&file.token_file, "token_file"),
            (&file.data_dir, "data_dir"),
            (&file.product_profile_id, "product_profile_id"),
        ] {
            if value.trim().is_empty() {
                return Err(format!("{what}: пустое значение"));
            }
        }
        if !file.url.starts_with("wss://") {
            return Err("url: UI-режим ходит только по wss://".into());
        }
        serafima_protocol::pin::client_config(&file.fingerprint).map_err(|e| format!("fingerprint: {e}"))?;
        check_path(&file.token_file, "token_file")?;
        check_path(&file.data_dir, "data_dir")?;
        Ok(UiConfig {
            server_id: file.server_id,
            url: file.url,
            fingerprint: file.fingerprint,
            token_file: PathBuf::from(file.token_file),
            data_dir: PathBuf::from(file.data_dir),
            product_profile_id: file.product_profile_id,
            text_protocol: file.text_protocol,
        })
    }

    pub fn read_token(&self) -> Result<String, String> {
        let raw =
            std::fs::read_to_string(&self.token_file).map_err(|e| format!("{}: {e}", self.token_file.display()))?;
        let token = raw.trim();
        if token.is_empty() {
            Err(format!("{}: пустой токен", self.token_file.display()))
        } else {
            Ok(token.to_string())
        }
    }
}

fn check_path(raw: &str, what: &str) -> Result<(), String> {
    if !raw.starts_with('/') {
        return Err(format!("{what}: не абсолютный путь"));
    }
    if raw.ends_with('/') || raw.contains("//") || raw.split('/').any(|s| s == "." || s == "..") {
        return Err(format!("{what}: не нормализованный путь"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_config(json: &str) -> Result<UiConfig, String> {
        static SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let dir = std::env::temp_dir().join(format!("ui-config-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let seq = SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let path = dir.join(format!("{seq}.json"));
        std::fs::write(&path, json).unwrap();
        UiConfig::load_for_tray(&path)
    }

    const VALID: &str = r#"{"server_id":"srv","url":"wss://host/ws","fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","token_file":"/tmp/t","data_dir":"/tmp/d","product_profile_id":"product-profile"}"#;

    #[test]
    fn valid_config_parses_with_profile_from_registry() {
        let config = write_config(VALID).unwrap();
        assert_eq!(config.server_id, "srv");
        assert_eq!(config.product_profile_id, "product-profile");
        assert_eq!(config.text_protocol, crate::text::wire::TextProtocol::V1);
    }

    #[test]
    fn text_protocol_is_explicit_and_unknown_versions_are_rejected() {
        let mut value: serde_json::Value = serde_json::from_str(VALID).unwrap();
        value["text_protocol"] = serde_json::json!("serafima.text.v2");
        assert_eq!(
            write_config(&value.to_string()).unwrap().text_protocol,
            crate::text::wire::TextProtocol::V2
        );
        value["text_protocol"] = serde_json::json!("serafima.text.v3");
        assert_eq!(
            write_config(&value.to_string()).unwrap().text_protocol,
            crate::text::wire::TextProtocol::V3
        );
        value["text_protocol"] = serde_json::json!("serafima.text.v4");
        assert!(write_config(&value.to_string()).is_err());
    }

    #[test]
    fn rejections() {
        for bad in [
            r#"{"server_id":"srv"}"#,
            r#"{"server_id":"srv","url":"wss://h","fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","token_file":"t","data_dir":"d","product_profile_id":"product-profile","extra":1}"#,
            r#"{"server_id":"srv","url":"https://h","fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","token_file":"t","data_dir":"d","product_profile_id":"product-profile"}"#,
            r#"{"server_id":"srv","url":"wss://h","fingerprint":"zz","token_file":"t","data_dir":"d","product_profile_id":"product-profile"}"#,
            r#"{"server_id":"","url":"wss://h","fingerprint":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","token_file":"t","data_dir":"d","product_profile_id":"product-profile"}"#,
            "not json",
        ] {
            assert!(write_config(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn paths_must_be_absolute_and_normalized() {
        for (token_file, data_dir) in [
            ("t", "/tmp/d"),
            ("/tmp/t", "d"),
            ("/tmp//t", "/tmp/d"),
            ("/tmp/t/../t", "/tmp/d"),
            ("/tmp/t/", "/tmp/d"),
        ] {
            let bad = VALID
                .replace(r#""/tmp/t""#, &format!(r#""{token_file}""#))
                .replace(r#""/tmp/d""#, &format!(r#""{data_dir}""#));
            assert!(write_config(&bad).is_err(), "пути {token_file} {data_dir}");
        }
    }
}

use std::path::{Path, PathBuf};

use serde::Deserialize;

pub const ENV_VAR: &str = "SERAFIMA_TEXT_CONFIG";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TextConfigFile {
    server_id: String,
    url: String,
    fingerprint: String,
    token_file: String,
    data_dir: String,
    #[serde(default)]
    text_protocol: super::wire::TextProtocol,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TextConfig {
    pub server_id: String,
    pub url: String,
    pub fingerprint: String,
    pub token_file: PathBuf,
    pub data_dir: PathBuf,
    pub protocol: super::wire::TextProtocol,
}

impl TextConfig {
    pub fn from_env() -> Result<Option<TextConfig>, String> {
        match std::env::var(ENV_VAR) {
            Err(std::env::VarError::NotPresent) => Ok(None),
            Err(std::env::VarError::NotUnicode(_)) => Err(format!("{ENV_VAR}: не unicode")),
            Ok(raw) if raw.trim().is_empty() => Err(format!("{ENV_VAR}: пустая")),
            Ok(raw) => Self::load(Path::new(&raw)).map(Some),
        }
    }

    pub fn load(path: &Path) -> Result<TextConfig, String> {
        let raw = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
        let file: TextConfigFile = serde_json::from_str(&raw).map_err(|e| format!("{}: {e}", path.display()))?;
        Self::build(
            file.server_id,
            file.url,
            file.fingerprint,
            file.token_file,
            file.data_dir,
            file.text_protocol,
        )
    }

    fn build(
        server_id: String,
        url: String,
        fingerprint: String,
        token_file: String,
        data_dir: String,
        protocol: super::wire::TextProtocol,
    ) -> Result<TextConfig, String> {
        for (value, what) in [
            (&server_id, "server_id"),
            (&url, "url"),
            (&fingerprint, "fingerprint"),
            (&token_file, "token_file"),
            (&data_dir, "data_dir"),
        ] {
            if value.trim().is_empty() {
                return Err(format!("{what}: пустое значение"));
            }
        }
        if !url.starts_with("wss://") {
            return Err("url: text-режим ходит только по wss://".into());
        }
        serafima_protocol::pin::client_config(&fingerprint).map_err(|e| format!("fingerprint: {e}"))?;
        Ok(TextConfig {
            server_id,
            url,
            fingerprint,
            token_file: PathBuf::from(token_file),
            data_dir: PathBuf::from(data_dir),
            protocol,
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

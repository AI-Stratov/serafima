//! Persistent local tray preferences, URL guard, and urgent-card deduplication.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::ui::UiError;

const PREFS_FILE: &str = "tray-prefs.json";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct TrayPrefs {
    pub hotkey: String,
    pub sound_enabled: bool,
    pub autostart: bool,
    pub theme: String,
    pub quiet_until: Option<String>,
    pub widget_enabled: bool,
    pub mic_device: Option<String>,
}

impl Default for TrayPrefs {
    fn default() -> Self {
        Self {
            hotkey: default_hotkey().to_string(),
            sound_enabled: false,
            autostart: false,
            theme: "auto".to_string(),
            quiet_until: None,
            widget_enabled: false,
            mic_device: None,
        }
    }
}

pub fn default_hotkey() -> &'static str {
    "Alt+Space"
}

pub fn prefs_path(data_dir: &Path) -> PathBuf {
    data_dir.join(PREFS_FILE)
}

pub fn load_prefs(data_dir: &Path) -> TrayPrefs {
    let path = prefs_path(data_dir);
    let Ok(raw) = std::fs::read_to_string(path) else {
        return TrayPrefs::default();
    };
    let mut prefs: TrayPrefs = serde_json::from_str(&raw).unwrap_or_default();
    if prefs.hotkey.trim().is_empty() {
        prefs.hotkey = default_hotkey().to_string();
    }
    if !matches!(prefs.theme.as_str(), "auto" | "light" | "dark") {
        prefs.theme = "auto".to_string();
    }
    prefs
}

pub fn save_prefs(data_dir: &Path, prefs: &TrayPrefs) -> Result<(), UiError> {
    std::fs::create_dir_all(data_dir).map_err(|e| {
        super::debug_log(&format!("prefs dir error: {e}"));
        UiError::new("prefs_io", "Не удалось подготовить каталог настроек")
    })?;
    let target = prefs_path(data_dir);
    let tmp = data_dir.join(format!("{PREFS_FILE}.tmp"));
    let body = serde_json::to_vec_pretty(prefs).map_err(|e| {
        super::debug_log(&format!("prefs json error: {e}"));
        UiError::new("prefs_io", "Не удалось сохранить настройки")
    })?;
    std::fs::write(&tmp, body).map_err(|e| {
        super::debug_log(&format!("prefs write error: {e}"));
        UiError::new("prefs_io", "Не удалось записать настройки на диск")
    })?;
    std::fs::rename(&tmp, &target).map_err(|e| {
        super::debug_log(&format!("prefs rename error: {e}"));
        UiError::new("prefs_io", "Не удалось обновить файл настроек")
    })?;
    Ok(())
}

pub fn validate_external_url(raw: &str) -> Result<String, UiError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.chars().any(|c| c.is_control() || c.is_whitespace()) {
        return Err(UiError::new("invalid_url", "Некорректная ссылка"));
    }
    let lower = trimmed.to_ascii_lowercase();
    let rest = if let Some(r) = lower.strip_prefix("https://") {
        r
    } else if let Some(r) = lower.strip_prefix("http://") {
        r
    } else {
        return Err(UiError::new(
            "forbidden_url",
            "Разрешены только http:// и https:// ссылки",
        ));
    };
    let host = rest.split(['/', '?', '#']).next().unwrap_or("");
    if host.is_empty() {
        return Err(UiError::new("invalid_url", "В ссылке отсутствует хост"));
    }
    Ok(trimmed.to_string())
}

pub fn detect_new_urgent_ids(
    seen: &mut HashSet<String>,
    seeded: bool,
    feed: &Value,
    quiet_active: bool,
) -> Vec<String> {
    let current: Vec<String> = feed
        .get("cards")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter(|c| c.get("urgency").and_then(Value::as_str) == Some("urgent"))
        .filter_map(|c| c.get("suggestion_id").and_then(Value::as_str).map(str::to_string))
        .collect();
    if !seeded {
        seen.extend(current);
        return Vec::new();
    }
    let mut fresh = Vec::new();
    for id in &current {
        if !seen.contains(id) && !quiet_active {
            fresh.push(id.clone());
        }
    }
    seen.clear();
    seen.extend(current);
    fresh
}

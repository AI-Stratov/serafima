//! Persistent local tray preferences, URL guard, and urgent-card deduplication.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::ui::UiError;

const PREFS_FILE: &str = "tray-prefs.json";

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum PanelMaterial {
    Matte,
    #[default]
    #[serde(other)]
    Glass,
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum WidgetSize {
    Strip,
    #[default]
    Card,
    Square,
    Overview,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct WidgetFormat {
    width: u32,
    height: u32,
    #[cfg(target_os = "macos")]
    glass_radius: f64,
    #[cfg(target_os = "macos")]
    matte_radius: f64,
}

impl WidgetSize {
    fn format(self) -> &'static WidgetFormat {
        static FORMATS: LazyLock<HashMap<WidgetSize, WidgetFormat>> = LazyLock::new(|| {
            serde_json::from_str(include_str!("../../../front/src/tray/widgetFormats.json"))
                .expect("valid floating widget formats")
        });
        &FORMATS[&self]
    }

    pub(crate) fn dimensions(self) -> (u32, u32) {
        let format = self.format();
        (format.width, format.height)
    }

    #[cfg(target_os = "macos")]
    pub(crate) fn radius(self, material: PanelMaterial) -> f64 {
        let format = self.format();
        match material {
            PanelMaterial::Glass => format.glass_radius,
            PanelMaterial::Matte => format.matte_radius,
        }
    }
}

fn read_widget_size<'de, D: serde::Deserializer<'de>>(value: D) -> Result<WidgetSize, D::Error> {
    Ok(WidgetSize::deserialize(value).unwrap_or_default())
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct TrayPrefs {
    pub hotkey: String,
    pub sound_enabled: bool,
    pub autostart: bool,
    pub theme: String,
    pub theme_surface: String,
    pub theme_material: PanelMaterial,
    pub theme_palette: String,
    pub quiet_until: Option<String>,
    pub widget_enabled: bool,
    #[serde(deserialize_with = "read_widget_size")]
    pub widget_size: WidgetSize,
    pub mic_device: Option<String>,
}

impl Default for TrayPrefs {
    fn default() -> Self {
        Self {
            hotkey: default_hotkey().to_string(),
            sound_enabled: false,
            autostart: false,
            theme: "auto".to_string(),
            theme_surface: "auto".to_string(),
            theme_material: PanelMaterial::default(),
            theme_palette: "default".to_string(),
            quiet_until: None,
            widget_enabled: false,
            widget_size: WidgetSize::default(),
            mic_device: None,
        }
    }
}

pub fn normalize_theme_appearance(raw: &str) -> String {
    match raw.trim() {
        "auto" | "light" | "dark" => raw.trim().to_string(),
        _ => "auto".to_string(),
    }
}

pub fn normalize_theme_surface(raw: &str) -> String {
    match raw.trim() {
        "auto" | "macos" | "windows" | "linux" | "omarchy" => raw.trim().to_string(),
        _ => "auto".to_string(),
    }
}

pub fn is_valid_theme_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id
            .chars()
            .all(|ch| ch.is_ascii_lowercase() || ch.is_ascii_digit() || ch == '-' || ch == '_')
}

pub fn normalize_theme_palette(raw: &str) -> String {
    let trimmed = raw.trim();
    if trimmed == "default" || trimmed == "omarchy-live" {
        return trimmed.to_string();
    }
    if let Some(id) = trimmed.strip_prefix("custom:")
        && is_valid_theme_id(id)
    {
        return format!("custom:{id}");
    }
    "default".to_string()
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
    prefs.theme = normalize_theme_appearance(&prefs.theme);
    prefs.theme_surface = normalize_theme_surface(&prefs.theme_surface);
    prefs.theme_palette = normalize_theme_palette(&prefs.theme_palette);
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

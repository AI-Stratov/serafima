//! Реестр тем оформления: пользовательские JSON-пакеты и автосинхронизация с Omarchy.

mod storage;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_opener::OpenerExt;

use super::TrayRuntime;
use super::prefs::is_valid_theme_id;
use crate::ui::UiError;

const THEMES_DIR_NAME: &str = "themes";
const MAX_THEME_FILE_BYTES: usize = 128 * 1024;
const MAX_TOKEN_LEN: usize = 160;

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct ThemeModeTokens {
    pub glass: Option<String>,
    pub widget_glass: Option<String>,
    pub solid: Option<String>,
    pub ink: Option<String>,
    pub sub: Option<String>,
    pub meta: Option<String>,
    pub hair: Option<String>,
    pub soft_line: Option<String>,
    pub wash: Option<String>,
    pub hover: Option<String>,
    pub selected: Option<String>,
    pub paper: Option<String>,
    pub base: Option<String>,
    pub dock: Option<String>,
    pub key: Option<String>,
    pub rim: Option<String>,
    pub card_edge: Option<String>,
    pub cta: Option<String>,
    pub on_cta: Option<String>,
    pub link: Option<String>,
    pub amber: Option<String>,
    pub focus: Option<String>,
    pub gitlab: Option<String>,
    pub jira: Option<String>,
    pub calendar: Option<String>,
    pub sentry: Option<String>,
    pub telegram: Option<String>,
    pub confluence: Option<String>,
    pub mail: Option<String>,
    pub danger: Option<String>,
    pub orb_light: Option<String>,
    pub orb_mid: Option<String>,
    pub orb_deep: Option<String>,
    pub orb_line: Option<String>,
    pub shadow: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct CustomThemePack {
    pub id: String,
    pub name: String,
    pub description: Option<String>,
    pub font_sans: Option<String>,
    pub font_mono: Option<String>,
    pub light: ThemeModeTokens,
    pub dark: ThemeModeTokens,
    pub readonly: bool,
    pub preview_swatches: Vec<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct OmarchyThemeSnapshot {
    pub theme_name: Option<String>,
    pub detected: bool,
    pub appearance: String,
    pub tokens: ThemeModeTokens,
    pub preview_swatches: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ThemeCatalogResponse {
    pub host_os: String,
    pub themes_dir: String,
    pub custom_themes: Vec<CustomThemePack>,
    pub omarchy: OmarchyThemeSnapshot,
}

pub fn themes_dir(data_dir: &Path) -> PathBuf {
    data_dir.join(THEMES_DIR_NAME)
}

pub fn host_os_name() -> &'static str {
    #[cfg(target_os = "macos")]
    {
        "macos"
    }
    #[cfg(target_os = "windows")]
    {
        "windows"
    }
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    {
        "linux"
    }
}

fn extra_themes_dir() -> Option<PathBuf> {
    std::env::var_os("SERAFIMA_THEMES_DIR")
        .map(PathBuf::from)
        .filter(|path| !path.as_os_str().is_empty())
}

fn omarchy_theme_dir() -> Option<PathBuf> {
    if let Some(custom) = std::env::var_os("SERAFIMA_OMARCHY_THEME_DIR")
        && !custom.is_empty()
    {
        return Some(PathBuf::from(custom));
    }
    let home = std::env::var_os("HOME").map(PathBuf::from)?;
    Some(home.join(".config/omarchy/current/theme"))
}

fn is_safe_css_value(raw: &str) -> bool {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > MAX_TOKEN_LEN {
        return false;
    }
    if trimmed
        .chars()
        .any(|ch| ch.is_control() || matches!(ch, ';' | '{' | '}' | '<' | '>' | '\\'))
    {
        return false;
    }
    let lower = trimmed.to_ascii_lowercase();
    !lower.contains("url(")
        && !lower.contains("expression(")
        && !lower.contains("@import")
        && !lower.contains("javascript:")
        && !lower.contains("data:")
}

fn validate_optional_css_field(raw: &Option<String>) -> Result<(), UiError> {
    if let Some(value) = raw
        && !is_safe_css_value(value)
    {
        return Err(UiError::new(
            "invalid_theme_token",
            "Некорректное или небезопасное значение CSS-токена темы",
        ));
    }
    Ok(())
}

fn validate_tokens(tokens: &ThemeModeTokens) -> Result<(), UiError> {
    let fields = [
        &tokens.glass,
        &tokens.widget_glass,
        &tokens.solid,
        &tokens.ink,
        &tokens.sub,
        &tokens.meta,
        &tokens.hair,
        &tokens.soft_line,
        &tokens.wash,
        &tokens.hover,
        &tokens.selected,
        &tokens.paper,
        &tokens.base,
        &tokens.dock,
        &tokens.key,
        &tokens.rim,
        &tokens.card_edge,
        &tokens.cta,
        &tokens.on_cta,
        &tokens.link,
        &tokens.amber,
        &tokens.focus,
        &tokens.gitlab,
        &tokens.jira,
        &tokens.calendar,
        &tokens.sentry,
        &tokens.telegram,
        &tokens.confluence,
        &tokens.mail,
        &tokens.danger,
        &tokens.orb_light,
        &tokens.orb_mid,
        &tokens.orb_deep,
        &tokens.orb_line,
        &tokens.shadow,
    ];
    for value in fields {
        validate_optional_css_field(value)?;
    }
    Ok(())
}

fn collect_swatches(light: &ThemeModeTokens, dark: &ThemeModeTokens) -> Vec<String> {
    let mut swatches = Vec::new();
    for candidate in [
        light.solid.as_ref().or(light.paper.as_ref()),
        light.cta.as_ref().or(light.link.as_ref()),
        dark.solid.as_ref().or(dark.paper.as_ref()),
        dark.cta.as_ref().or(dark.amber.as_ref()),
    ]
    .into_iter()
    .flatten()
    {
        let clean = candidate.trim();
        if !clean.is_empty() && !swatches.iter().any(|existing| existing == clean) {
            swatches.push(clean.to_string());
        }
    }
    swatches
}

fn normalize_and_validate_pack(mut pack: CustomThemePack, readonly: bool) -> Result<CustomThemePack, UiError> {
    pack.id = pack.id.trim().to_string();
    pack.name = pack.name.trim().to_string();
    if !is_valid_theme_id(&pack.id) {
        return Err(UiError::new(
            "invalid_theme_id",
            "Идентификатор темы должен состоять из строчных латинских букв, цифр, - и _",
        ));
    }
    if pack.name.is_empty() || pack.name.len() > 80 {
        return Err(UiError::new("invalid_theme_name", "Укажите короткое название темы"));
    }
    validate_optional_css_field(&pack.font_sans)?;
    validate_optional_css_field(&pack.font_mono)?;
    validate_tokens(&pack.light)?;
    validate_tokens(&pack.dark)?;
    pack.readonly = readonly;
    pack.preview_swatches = pack
        .preview_swatches
        .into_iter()
        .map(|s| s.trim().to_string())
        .filter(|s| is_safe_css_value(s))
        .take(5)
        .collect();
    if pack.preview_swatches.is_empty() {
        pack.preview_swatches = collect_swatches(&pack.light, &pack.dark);
    }
    Ok(pack)
}

fn parse_hex_color(raw: &str) -> Option<(u8, u8, u8)> {
    let cleaned = raw
        .trim()
        .trim_matches(|ch| ch == '"' || ch == '\'')
        .strip_prefix('#')
        .or_else(|| raw.trim().trim_matches(|ch| ch == '"' || ch == '\'').strip_prefix("0x"))
        .or_else(|| raw.trim().trim_matches(|ch| ch == '"' || ch == '\'').strip_prefix("0X"))?;
    if cleaned.len() != 6 || !cleaned.is_ascii() {
        return None;
    }
    let r = u8::from_str_radix(&cleaned[0..2], 16).ok()?;
    let g = u8::from_str_radix(&cleaned[2..4], 16).ok()?;
    let b = u8::from_str_radix(&cleaned[4..6], 16).ok()?;
    Some((r, g, b))
}

fn format_hex((r, g, b): (u8, u8, u8)) -> String {
    format!("#{r:02x}{g:02x}{b:02x}")
}

fn rgba((r, g, b): (u8, u8, u8), alpha: f32) -> String {
    format!("rgba({r}, {g}, {b}, {alpha:.2})")
}

fn mix_rgb(a: (u8, u8, u8), b: (u8, u8, u8), b_weight: f32) -> (u8, u8, u8) {
    let w = b_weight.clamp(0.0, 1.0);
    let mix_channel =
        |ca: u8, cb: u8| -> u8 { ((ca as f32) * (1.0 - w) + (cb as f32) * w).round().clamp(0.0, 255.0) as u8 };
    (mix_channel(a.0, b.0), mix_channel(a.1, b.1), mix_channel(a.2, b.2))
}

fn relative_luma((r, g, b): (u8, u8, u8)) -> f32 {
    (0.2126 * (r as f32) + 0.7152 * (g as f32) + 0.0722 * (b as f32)) / 255.0
}

fn strip_toml_comment(line: &str) -> &str {
    let mut in_single = false;
    let mut in_double = false;
    for (idx, ch) in line.char_indices() {
        match ch {
            '\'' if !in_double => in_single = !in_single,
            '"' if !in_single => in_double = !in_double,
            '#' if !in_single && !in_double => return &line[..idx],
            _ => {}
        }
    }
    line
}

fn parse_toml_kv(raw: &str) -> BTreeMap<String, String> {
    let mut map = BTreeMap::new();
    let mut section = String::new();
    for line in raw.lines() {
        let clean = strip_toml_comment(line).trim();
        if clean.is_empty() {
            continue;
        }
        if clean.starts_with('[') && clean.ends_with(']') {
            section = clean[1..clean.len() - 1].trim().to_ascii_lowercase();
            continue;
        }
        let Some((key, value)) = clean.split_once('=') else {
            continue;
        };
        let key = key.trim().to_ascii_lowercase();
        let value = value.trim().trim_matches(|ch| ch == '"' || ch == '\'').to_string();
        if section.is_empty() {
            map.insert(key, value);
        } else {
            map.insert(format!("{section}.{key}"), value);
        }
    }
    map
}

pub fn load_omarchy_theme_from_dir(dir: &Path) -> OmarchyThemeSnapshot {
    if !dir.is_dir() {
        return OmarchyThemeSnapshot {
            appearance: "dark".to_string(),
            ..OmarchyThemeSnapshot::default()
        };
    }

    let theme_name = std::fs::read_link(dir)
        .ok()
        .and_then(|target| target.file_name().map(|name| name.to_string_lossy().to_string()))
        .filter(|name| !name.trim().is_empty());

    let colors_map = ["colors.toml", "alacritty.toml"]
        .into_iter()
        .find_map(|file| std::fs::read_to_string(dir.join(file)).ok())
        .map(|raw| parse_toml_kv(&raw))
        .unwrap_or_default();

    let pick = |keys: &[&str]| -> Option<(u8, u8, u8)> {
        keys.iter()
            .find_map(|key| colors_map.get(*key).and_then(|val| parse_hex_color(val)))
    };

    let Some(bg) = pick(&["background", "colors.primary.background"]) else {
        return OmarchyThemeSnapshot {
            theme_name,
            detected: false,
            appearance: "dark".to_string(),
            ..OmarchyThemeSnapshot::default()
        };
    };
    let is_light = relative_luma(bg) > 0.52;
    let fg = pick(&["foreground", "colors.primary.foreground"]).unwrap_or(if is_light {
        (24, 24, 28)
    } else {
        (235, 238, 244)
    });
    let accent = pick(&["accent", "color4", "colors.normal.blue", "color6", "colors.normal.cyan"])
        .unwrap_or(if is_light { (15, 83, 170) } else { (114, 173, 255) });
    let red = pick(&["color1", "colors.normal.red"]).unwrap_or((224, 92, 92));
    let green = pick(&["color2", "colors.normal.green"]).unwrap_or((70, 176, 128));
    let yellow = pick(&["color3", "colors.normal.yellow"]).unwrap_or((224, 165, 62));
    let blue = pick(&["color4", "colors.normal.blue"]).unwrap_or(accent);
    let magenta = pick(&["color5", "colors.normal.magenta"]).unwrap_or((196, 108, 172));
    let cyan = pick(&["color6", "colors.normal.cyan"]).unwrap_or(accent);

    let panel_bg = if is_light {
        mix_rgb(bg, (255, 255, 255), 0.35)
    } else {
        mix_rgb(bg, (255, 255, 255), 0.04)
    };
    let paper_bg = if is_light {
        mix_rgb(bg, (255, 255, 255), 0.65)
    } else {
        mix_rgb(bg, (255, 255, 255), 0.08)
    };
    let on_cta = if relative_luma(accent) > 0.58 {
        "#111318"
    } else {
        "#f7f9fc"
    };

    let tokens = ThemeModeTokens {
        glass: Some(rgba(panel_bg, 0.94)),
        widget_glass: Some(rgba(panel_bg, 0.94)),
        solid: Some(format_hex(panel_bg)),
        ink: Some(format_hex(fg)),
        sub: Some(rgba(fg, 0.72)),
        meta: Some(rgba(fg, 0.52)),
        hair: Some(rgba(accent, 0.42)),
        soft_line: Some(rgba(fg, 0.14)),
        wash: Some(rgba(fg, 0.06)),
        hover: Some(rgba(fg, 0.10)),
        selected: Some(rgba(accent, 0.18)),
        paper: Some(format_hex(paper_bg)),
        base: Some(format_hex(bg)),
        dock: Some(format_hex(paper_bg)),
        key: Some(rgba(fg, 0.09)),
        rim: Some(rgba(accent, 0.48)),
        card_edge: Some(rgba(fg, 0.14)),
        cta: Some(format_hex(accent)),
        on_cta: Some(on_cta.to_string()),
        link: Some(format_hex(accent)),
        amber: Some(format_hex(yellow)),
        focus: Some(rgba(accent, 0.44)),
        gitlab: Some(format_hex(yellow)),
        jira: Some(format_hex(blue)),
        calendar: Some(format_hex(green)),
        sentry: Some(format_hex(magenta)),
        telegram: Some(format_hex(cyan)),
        confluence: Some(format_hex(blue)),
        mail: Some(format_hex(red)),
        danger: Some(format_hex(red)),
        orb_light: Some(format_hex(mix_rgb(accent, (255, 255, 255), 0.35))),
        orb_mid: Some(format_hex(accent)),
        orb_deep: Some(format_hex(mix_rgb(accent, bg, 0.45))),
        orb_line: Some(format_hex(fg)),
        shadow: Some("none".to_string()),
    };

    OmarchyThemeSnapshot {
        theme_name,
        detected: true,
        appearance: if is_light { "light" } else { "dark" }.to_string(),
        preview_swatches: vec![format_hex(bg), format_hex(paper_bg), format_hex(accent), format_hex(fg)],
        tokens,
    }
}

fn catalog_with_omarchy(data_dir: &Path, omarchy: OmarchyThemeSnapshot) -> ThemeCatalogResponse {
    let dir = themes_dir(data_dir);
    let mut custom_themes: Vec<_> = storage::installed_themes(data_dir)
        .into_values()
        .map(|entry| entry.pack)
        .collect();
    custom_themes.sort_by(|a, b| a.name.cmp(&b.name).then_with(|| a.id.cmp(&b.id)));

    ThemeCatalogResponse {
        host_os: host_os_name().to_string(),
        themes_dir: dir.to_string_lossy().to_string(),
        custom_themes,
        omarchy,
    }
}

pub fn build_theme_catalog(data_dir: &Path) -> ThemeCatalogResponse {
    let omarchy = omarchy_theme_dir()
        .map(|path| load_omarchy_theme_from_dir(&path))
        .unwrap_or_else(|| OmarchyThemeSnapshot {
            appearance: "dark".to_string(),
            ..OmarchyThemeSnapshot::default()
        });

    catalog_with_omarchy(data_dir, omarchy)
}

#[cfg(target_os = "macos")]
pub(super) fn sync_widget_appearance(prefs: &super::prefs::TrayPrefs, catalog: &ThemeCatalogResponse) {
    if !super::native_widget::publish_appearance(prefs, catalog) {
        super::debug_log("could not update widget appearance");
    }
}

fn require_available_palette(available: bool) -> Result<(), UiError> {
    if available {
        Ok(())
    } else {
        Err(UiError::new("theme_unavailable", "Выбранная палитра больше недоступна"))
    }
}

pub(super) fn validate_palette(data_dir: &Path, palette: &str) -> Result<(), UiError> {
    match palette {
        "default" => Ok(()),
        "omarchy-live" => {
            require_available_palette(omarchy_theme_dir().is_some_and(|dir| load_omarchy_theme_from_dir(&dir).detected))
        }
        _ => {
            let id = palette
                .strip_prefix("custom:")
                .filter(|id| is_valid_theme_id(id))
                .ok_or_else(|| UiError::new("invalid_theme_palette", "Некорректная цветовая палитра"))?;
            require_available_palette(storage::registered_theme(data_dir, id)?.is_some())
        }
    }
}

#[tauri::command]
pub fn ui_tray_themes_list(
    app: AppHandle,
    runtime: State<'_, TrayRuntime>,
    refresh: Option<bool>,
) -> ThemeCatalogResponse {
    let _guard = runtime.theme_access.lock().unwrap();
    let catalog = build_theme_catalog(&runtime.data_dir);
    #[cfg(target_os = "macos")]
    sync_widget_appearance(&runtime.prefs.lock().unwrap(), &catalog);
    if refresh.unwrap_or(false) {
        let _ = app.emit("tray://themes", &catalog);
    }
    catalog
}

#[tauri::command]
pub fn ui_tray_theme_import(
    app: AppHandle,
    runtime: State<'_, TrayRuntime>,
    raw_json: String,
) -> Result<CustomThemePack, UiError> {
    let _guard = runtime.theme_access.lock().unwrap();
    let mut prefs = runtime.prefs.lock().unwrap();
    let previous = prefs.theme_palette.clone();
    let result = storage::import_and_select(&runtime.data_dir, &mut prefs, &raw_json);
    if result.is_ok() {
        let catalog = build_theme_catalog(&runtime.data_dir);
        #[cfg(target_os = "macos")]
        sync_widget_appearance(&prefs, &catalog);
        let _ = app.emit("tray://themes", &catalog);
    }
    if prefs.theme_palette != previous {
        let _ = app.emit("tray://prefs", &*prefs);
    }
    result
}

#[tauri::command]
pub fn ui_tray_theme_delete(
    app: AppHandle,
    runtime: State<'_, TrayRuntime>,
    theme_id: String,
) -> Result<ThemeCatalogResponse, UiError> {
    let _guard = runtime.theme_access.lock().unwrap();
    let mut prefs = runtime.prefs.lock().unwrap();
    let before = prefs.theme_palette.clone();
    let removed = storage::remove_theme(&runtime.data_dir, &mut prefs, theme_id.trim());
    if prefs.theme_palette != before {
        let _ = app.emit("tray://prefs", &*prefs);
    }
    let catalog = build_theme_catalog(&runtime.data_dir);
    #[cfg(target_os = "macos")]
    sync_widget_appearance(&prefs, &catalog);
    removed?;
    let _ = app.emit("tray://themes", &catalog);
    Ok(catalog)
}

fn changed_omarchy_catalog(
    data_dir: &Path,
    dir: &Path,
    previous: &mut OmarchyThemeSnapshot,
) -> Option<ThemeCatalogResponse> {
    let current = load_omarchy_theme_from_dir(dir);
    if *previous == current {
        return None;
    }
    *previous = current.clone();
    Some(catalog_with_omarchy(data_dir, current))
}

pub(super) fn watch_omarchy(app: AppHandle) {
    use std::time::Duration;
    const LIVE_REFRESH: Duration = Duration::from_secs(3);
    const SOURCE_DISCOVERY: Duration = Duration::from_secs(30);
    let Some(dir) = omarchy_theme_dir() else { return };
    let mut previous = load_omarchy_theme_from_dir(&dir);
    tauri::async_runtime::spawn(async move {
        loop {
            let interval = if previous.detected {
                LIVE_REFRESH
            } else {
                SOURCE_DISCOVERY
            };
            tokio::time::sleep(interval).await;
            let runtime = app.state::<TrayRuntime>();
            let _guard = runtime.theme_access.lock().unwrap();
            if let Some(catalog) = changed_omarchy_catalog(&runtime.data_dir, &dir, &mut previous) {
                #[cfg(target_os = "macos")]
                sync_widget_appearance(&runtime.prefs.lock().unwrap(), &catalog);
                let _ = app.emit("tray://themes", &catalog);
            }
        }
    });
}

#[tauri::command]
pub fn ui_tray_open_themes_dir(app: AppHandle, runtime: State<'_, TrayRuntime>) -> Result<(), UiError> {
    let dir = themes_dir(&runtime.data_dir);
    std::fs::create_dir_all(&dir).map_err(|e| {
        super::debug_log(&format!("themes dir create error: {e}"));
        UiError::new("themes_io", "Не удалось подготовить папку тем")
    })?;
    app.opener()
        .open_path(dir.to_string_lossy().as_ref(), None::<&str>)
        .map_err(|e| {
            super::debug_log(&format!("open themes dir error: {e}"));
            UiError::new("themes_open_failed", "Не удалось открыть папку тем")
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn custom_theme_validation_rejects_css_injection_and_bad_id() {
        let mut pack = CustomThemePack {
            id: "../evil".to_string(),
            name: "Bad".to_string(),
            ..CustomThemePack::default()
        };
        assert!(normalize_and_validate_pack(pack.clone(), false).is_err());

        pack.id = "good-theme".to_string();
        pack.light.cta = Some("#0F53AA; background: url(https://evil)".to_string());
        assert!(normalize_and_validate_pack(pack.clone(), false).is_err());

        pack.light.cta = Some("#0F53AA".to_string());
        pack.light.solid = Some("#F4F5FB".to_string());
        let ok = normalize_and_validate_pack(pack, false).unwrap();
        assert_eq!(ok.preview_swatches, vec!["#F4F5FB", "#0F53AA"]);
    }

    #[cfg(unix)]
    #[test]
    fn live_omarchy_tracks_file_edits_directory_switches_and_removal() {
        use std::os::unix::fs::symlink;
        let root = std::env::temp_dir().join(format!("serafima-theme-live-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let first = root.join("first");
        let second = root.join("second");
        std::fs::create_dir_all(&first).unwrap();
        std::fs::create_dir_all(&second).unwrap();
        let active = root.join("active");
        symlink(&first, &active).unwrap();
        let mut previous = load_omarchy_theme_from_dir(&active);
        std::fs::write(first.join("colors.toml"), r##"background = "#363638""##).unwrap();
        let edit = changed_omarchy_catalog(&root, &active, &mut previous).unwrap();
        assert!(edit.omarchy.detected);
        assert!(require_available_palette(edit.omarchy.detected).is_ok());
        assert_eq!(edit.omarchy.appearance, "dark");
        assert!(changed_omarchy_catalog(&root, &active, &mut previous).is_none());
        std::fs::write(second.join("colors.toml"), r##"background = "#ffffee""##).unwrap();
        std::fs::remove_file(&active).unwrap();
        symlink(&second, &active).unwrap();
        let switched = changed_omarchy_catalog(&root, &active, &mut previous).unwrap();
        assert_eq!(switched.omarchy.appearance, "light");
        assert_eq!(switched.omarchy.theme_name.as_deref(), Some("second"));
        std::fs::remove_file(active.join("colors.toml")).unwrap();
        let unavailable = changed_omarchy_catalog(&root, &active, &mut previous).unwrap();
        assert!(!unavailable.omarchy.detected);
        assert_eq!(
            require_available_palette(unavailable.omarchy.detected)
                .unwrap_err()
                .code,
            "theme_unavailable"
        );
        assert!(!load_omarchy_theme_from_dir(&active).detected);
        assert!(parse_hex_color("#aéabc").is_none());
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn omarchy_parser_reads_dark_colors_and_light_alacritty() {
        let dir = std::env::temp_dir().join(format!("serafima-omarchy-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();

        std::fs::write(
            dir.join("colors.toml"),
            r##"
# Tokyo Night
background = "#1a1b26"
foreground = "#c0caf5"
accent = "#7aa2f7"
color1 = "#f7768e"
color2 = "#9ece6a"
color3 = "#e0af68"
color4 = "#7aa2f7"
"##,
        )
        .unwrap();
        let dark = load_omarchy_theme_from_dir(&dir);
        assert!(dark.detected);
        assert_eq!(dark.appearance, "dark");
        assert_eq!(dark.tokens.base.as_deref(), Some("#1a1b26"));
        assert_eq!(dark.tokens.cta.as_deref(), Some("#7aa2f7"));

        std::fs::remove_file(dir.join("colors.toml")).unwrap();
        std::fs::write(
            dir.join("alacritty.toml"),
            r##"
[colors.primary]
background = "0xfaf8f5"
foreground = "0x1d2021"

[colors.normal]
blue = "0x0f53aa"
yellow = "0xd79921"
"##,
        )
        .unwrap();
        let light = load_omarchy_theme_from_dir(&dir);
        assert!(light.detected);
        assert_eq!(light.appearance, "light");
        assert_eq!(light.tokens.base.as_deref(), Some("#faf8f5"));
        assert_eq!(light.tokens.cta.as_deref(), Some("#0f53aa"));

        let _ = std::fs::remove_dir_all(&dir);
    }
}

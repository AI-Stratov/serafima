//! Tauri IPC commands for tray feed, rules, preferences, diagnostics, and Action Gate writes.

use std::sync::atomic::Ordering;

use serde::Deserialize;
use serde_json::{Map, Value, json};
use tauri::{AppHandle, State};
use tauri_plugin_autostart::ManagerExt as AutostartExt;
use tauri_plugin_opener::OpenerExt;

use super::hotkey::apply_hotkey;
use super::icons::TrayPresence;
use super::prefs::{TrayPrefs, WidgetSize, save_prefs, validate_external_url};
use super::window::{
    hide_popover, hide_settings, hide_widget, set_widget_enabled, show_popover, show_settings, show_widget,
};
use super::{
    TrayRuntime, app_version, debug_log, emit_surfaces, play_urgent_sound_if_enabled, update_presence_from_feed,
};
use crate::ui::UiError;
use crate::ui::controller::Controller;

#[derive(Debug, Deserialize)]
pub struct SavePrefsInput {
    pub hotkey: Option<String>,
    pub sound_enabled: Option<bool>,
    pub autostart: Option<bool>,
    pub theme: Option<String>,
    pub theme_surface: Option<String>,
    pub theme_material: Option<super::prefs::PanelMaterial>,
    pub theme_palette: Option<String>,
    pub widget_enabled: Option<bool>,
    pub widget_size: Option<WidgetSize>,
    #[serde(default, deserialize_with = "read_mic_change")]
    pub mic_device: Option<Option<String>>,
}

// Missing keeps the selected device. An explicit null selects the system default.
fn read_mic_change<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<Option<Option<String>>, D::Error> {
    Option::<String>::deserialize(deserializer).map(Some)
}

impl SavePrefsInput {
    pub(super) fn apply_to(self, prefs: &mut TrayPrefs, hotkey_accepted: bool) {
        if hotkey_accepted && let Some(hotkey) = self.hotkey {
            prefs.hotkey = hotkey.trim().to_owned();
        }
        if let Some(sound) = self.sound_enabled {
            prefs.sound_enabled = sound;
        }
        if let Some(autostart) = self.autostart {
            prefs.autostart = autostart;
        }
        if let Some(theme) = self.theme {
            prefs.theme = theme;
        }
        if let Some(surface) = self.theme_surface {
            prefs.theme_surface = surface;
        }
        if let Some(material) = self.theme_material {
            prefs.theme_material = material;
        }
        if let Some(palette) = self.theme_palette {
            prefs.theme_palette = palette;
        }
        if let Some(enabled) = self.widget_enabled {
            prefs.widget_enabled = enabled;
        }
        if let Some(size) = self.widget_size {
            prefs.widget_size = size;
        }
        if let Some(device) = self.mic_device {
            prefs.mic_device = device.map(|s| s.trim().to_string()).filter(|s| !s.is_empty());
        }
    }
}

#[derive(Debug, Default, Deserialize)]
pub struct ActionGateInput {
    pub source_kind: String,
    pub action_kind: String,
    pub operation: String,
    pub target: String,
    pub body: Option<String>,
    pub emoji: Option<String>,
    pub preview_token: Option<String>,
    pub content_hash: Option<String>,
    pub rewrite_instruction: Option<String>,
    pub project_key: Option<String>,
    #[serde(default)]
    pub status: Option<String>,
    #[serde(default)]
    pub assigned_to: Option<String>,
    #[serde(default)]
    pub is_bookmarked: Option<bool>,
    #[serde(default)]
    pub is_public: Option<bool>,
    #[serde(default)]
    pub has_seen: Option<bool>,
}

enum ActionKindMode {
    Comment,
    React,
    SentryUpdate,
}

fn is_valid_sha256_hex(raw: &str) -> bool {
    raw.len() == 64 && raw.bytes().all(|b| b.is_ascii_hexdigit())
}

fn insert_sentry_update_fields(payload: &mut Map<String, Value>, input: &ActionGateInput) -> Result<bool, UiError> {
    let mut has_any = false;
    if let Some(status) = input.status.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        if !matches!(status, "resolved" | "unresolved" | "ignored" | "resolvedInNextRelease") {
            return Err(UiError::new("bad_request", "Недопустимый статус issue Sentry"));
        }
        payload.insert("status".to_string(), Value::String(status.to_string()));
        has_any = true;
    }
    if let Some(assigned) = input.assigned_to.as_deref() {
        payload.insert("assigned_to".to_string(), Value::String(assigned.trim().to_string()));
        has_any = true;
    }
    if let Some(flag) = input.is_bookmarked {
        payload.insert("is_bookmarked".to_string(), Value::Bool(flag));
        has_any = true;
    }
    if let Some(flag) = input.is_public {
        payload.insert("is_public".to_string(), Value::Bool(flag));
        has_any = true;
    }
    if let Some(flag) = input.has_seen {
        payload.insert("has_seen".to_string(), Value::Bool(flag));
        has_any = true;
    }
    Ok(has_any)
}

pub fn build_action_gate_request(input: &ActionGateInput) -> Result<(&'static str, &'static str, Value), UiError> {
    let op = input.operation.trim();
    if !matches!(op, "preview" | "rewrite" | "confirm" | "cancel") {
        return Err(UiError::new("bad_request", "Неизвестная операция черновика"));
    }

    let (provider, command, target_field, mode) = match (input.source_kind.trim(), input.action_kind.trim()) {
        ("gitlab", "mr_comment") => ("gitlab", "mr_comment", "mr_url", ActionKindMode::Comment),
        ("gitlab", "mr_react") => ("gitlab", "mr_react", "mr_url", ActionKindMode::React),
        ("jira", "issue_comment" | "add_comment") => ("jira", "add_comment", "issue_key", ActionKindMode::Comment),
        ("sentry", "issue_update" | "update_issue") => {
            ("sentry", "update_issue", "issue_id", ActionKindMode::SentryUpdate)
        }
        _ => {
            return Err(UiError::new(
                "unsupported",
                "Это действие поддерживается только для Jira, GitLab и Sentry",
            ));
        }
    };

    let target = input.target.trim();
    if target.is_empty() {
        return Err(UiError::new("bad_request", "Не указана цель действия"));
    }

    let mut payload = Map::new();
    payload.insert("operation".to_string(), Value::String(op.to_string()));
    payload.insert(target_field.to_string(), Value::String(target.to_string()));

    if let Some(project_key) = input.project_key.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        payload.insert("project_key".to_string(), Value::String(project_key.to_string()));
    }

    let clean_body = input.body.as_deref().map(str::trim).filter(|s| !s.is_empty());
    let clean_emoji = input.emoji.as_deref().map(str::trim).filter(|s| !s.is_empty());
    let clean_token = input.preview_token.as_deref().map(str::trim).filter(|s| !s.is_empty());
    let clean_hash = input.content_hash.as_deref().map(str::trim).filter(|s| !s.is_empty());
    let clean_rewrite = input
        .rewrite_instruction
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());

    match op {
        "preview" => match mode {
            ActionKindMode::React => {
                let emoji = clean_emoji.ok_or_else(|| UiError::new("bad_request", "Выбери реакцию"))?;
                if !matches!(emoji, "thumbsup" | "eyes" | "white_check_mark") {
                    return Err(UiError::new("bad_request", "Недопустимая реакция"));
                }
                payload.insert("emoji".to_string(), Value::String(emoji.to_string()));
            }
            ActionKindMode::Comment => {
                let body = clean_body.ok_or_else(|| UiError::new("bad_request", "Текст комментария пуст"))?;
                payload.insert("body".to_string(), Value::String(body.to_string()));
            }
            ActionKindMode::SentryUpdate => {
                if !insert_sentry_update_fields(&mut payload, input)? {
                    return Err(UiError::new(
                        "bad_request",
                        "Укажи хотя бы одно поле изменения issue Sentry",
                    ));
                }
                if let Some(body) = clean_body {
                    payload.insert("body".to_string(), Value::String(body.to_string()));
                }
            }
        },
        "rewrite" if matches!(mode, ActionKindMode::React) => {
            return Err(UiError::new("unsupported", "У реакции нет текста для пересборки"));
        }
        "rewrite" => {
            let token = clean_token.ok_or_else(|| {
                UiError::new("preview_token_invalid", "Нет токена черновика - собери черновик заново")
            })?;
            let instruction = clean_rewrite
                .ok_or_else(|| UiError::new("bad_request", "Напиши короткую правку для пересборки черновика"))?;
            payload.insert("preview_token".to_string(), Value::String(token.to_string()));
            payload.insert(
                "rewrite_instruction".to_string(),
                Value::String(instruction.to_string()),
            );
        }
        "confirm" => {
            let token = clean_token
                .ok_or_else(|| UiError::new("confirmation_required", "Для отправки нужен серверный черновик"))?;
            let hash = clean_hash
                .filter(|h| is_valid_sha256_hex(h))
                .ok_or_else(|| UiError::new("content_hash_mismatch", "Некорректная подпись черновика"))?;
            payload.insert("preview_token".to_string(), Value::String(token.to_string()));
            payload.insert("content_hash".to_string(), Value::String(hash.to_string()));
            match mode {
                ActionKindMode::React => {
                    if let Some(emoji) = clean_emoji {
                        payload.insert("emoji".to_string(), Value::String(emoji.to_string()));
                    }
                }
                ActionKindMode::Comment => {
                    if let Some(body) = clean_body {
                        payload.insert("body".to_string(), Value::String(body.to_string()));
                    }
                }
                ActionKindMode::SentryUpdate => {
                    insert_sentry_update_fields(&mut payload, input)?;
                    if let Some(body) = clean_body {
                        payload.insert("body".to_string(), Value::String(body.to_string()));
                    }
                }
            }
        }
        "cancel" => {
            let token =
                clean_token.ok_or_else(|| UiError::new("preview_token_invalid", "Нет токена черновика для отмены"))?;
            payload.insert("preview_token".to_string(), Value::String(token.to_string()));
        }
        _ => unreachable!(),
    }

    Ok((provider, command, Value::Object(payload)))
}

#[tauri::command]
pub fn ui_tray_state(app: AppHandle, controller: State<'_, Controller>, runtime: State<'_, TrayRuntime>) -> Value {
    let prefs = runtime.prefs.lock().unwrap().clone();
    let hotkey = runtime.hotkey.lock().unwrap().clone();
    let presence = *runtime.presence.lock().unwrap();
    let autostart_enabled = app.autolaunch().is_enabled().unwrap_or(prefs.autostart);
    json!({
        "server_id": controller.server_id(),
        "app_version": app_version(&app),
        "presence": presence.as_str(),
        "connected": runtime.connected.load(Ordering::Relaxed),
        "prefs": prefs,
        "hotkey": hotkey,
        "autostart_enabled": autostart_enabled,
    })
}

#[tauri::command]
pub async fn ui_tray_feed(
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
) -> Result<Value, UiError> {
    let res = controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await;
    match res {
        Ok(feed) => {
            runtime.connected.store(true, Ordering::Relaxed);
            update_presence_from_feed(&runtime, &feed);
            play_urgent_sound_if_enabled(&runtime, &feed);
            Ok(feed)
        }
        Err(err) => {
            runtime.record_diagnostic("feed", &err.code, &err.message);
            if !runtime.connected.load(Ordering::Relaxed) {
                runtime.set_presence(TrayPresence::Offline);
            }
            Err(err)
        }
    }
}

#[tauri::command]
pub async fn ui_tray_mutate(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    suggestion_id: String,
    action: String,
    snooze_minutes: Option<u32>,
) -> Result<Value, UiError> {
    let mut input = json!({
        "suggestion_id": suggestion_id,
        "action": action,
    });
    if let Some(minutes) = snooze_minutes {
        input["snooze_minutes"] = json!(minutes);
    }
    let out = controller.direct_command("suggestions", "mutate", input).await?;
    if let Ok(feed) = controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await
    {
        runtime.connected.store(true, Ordering::Relaxed);
        update_presence_from_feed(&runtime, &feed);
        emit_surfaces(&app, "tray://feed", feed.clone());
        return Ok(json!({ "mutation": out, "feed": feed }));
    }
    Ok(json!({ "mutation": out }))
}

#[tauri::command]
pub async fn ui_tray_feedback(
    controller: State<'_, Controller>,
    suggestion_id: String,
    verdict: String,
    note: Option<String>,
) -> Result<Value, UiError> {
    let mut input = json!({
        "suggestion_id": suggestion_id,
        "verdict": verdict,
    });
    if let Some(note_text) = note {
        let trimmed = note_text.trim();
        if !trimmed.is_empty() {
            input["note"] = json!(trimmed);
        }
    }
    controller.direct_command("suggestions", "feedback", input).await
}

#[tauri::command]
pub async fn ui_tray_set_quiet(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    minutes: u32,
) -> Result<Value, UiError> {
    let clamped = minutes.min(1440);
    let out = controller
        .direct_command("suggestions", "set_quiet", json!({ "minutes": clamped }))
        .await?;
    let quiet_until = out.get("quiet_until").and_then(Value::as_str).map(str::to_string);
    {
        let mut prefs = runtime.prefs.lock().unwrap();
        prefs.quiet_until = quiet_until.clone();
        let _ = save_prefs(&runtime.data_dir, &prefs);
    }
    if let Ok(feed) = controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await
    {
        runtime.connected.store(true, Ordering::Relaxed);
        update_presence_from_feed(&runtime, &feed);
        emit_surfaces(&app, "tray://feed", feed.clone());
        return Ok(json!({ "quiet_until": quiet_until, "feed": feed }));
    }
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_rules_list(
    controller: State<'_, Controller>,
    include_disabled: Option<bool>,
) -> Result<Value, UiError> {
    controller
        .direct_query(
            "company_context",
            "rules_list",
            json!({ "include_disabled": include_disabled.unwrap_or(true) }),
        )
        .await
}

#[tauri::command]
pub async fn ui_tray_rule_toggle(
    controller: State<'_, Controller>,
    rule_id: String,
    enabled: bool,
) -> Result<Value, UiError> {
    controller
        .direct_command(
            "company_context",
            "rule_toggle",
            json!({ "rule_id": rule_id, "enabled": enabled }),
        )
        .await
}

#[tauri::command]
pub async fn ui_tray_rule_upsert(controller: State<'_, Controller>, input: Value) -> Result<Value, UiError> {
    controller.direct_command("company_context", "rule_upsert", input).await
}

#[tauri::command]
pub fn ui_tray_save_prefs(
    app: AppHandle,
    runtime: State<'_, TrayRuntime>,
    input: SavePrefsInput,
) -> Result<Value, UiError> {
    if let Some(theme) = input.theme.as_deref()
        && !matches!(theme, "auto" | "light" | "dark")
    {
        return Err(UiError::new("invalid_theme", "Допустимы темы auto, light, dark"));
    }
    if let Some(surface) = input.theme_surface.as_deref()
        && !matches!(surface, "auto" | "macos" | "windows" | "linux" | "omarchy")
    {
        return Err(UiError::new(
            "invalid_theme_surface",
            "Допустимы стили поверхности auto, macos, windows, linux, omarchy",
        ));
    }
    let _palette_guard = runtime.theme_access.lock().unwrap();
    if let Some(palette) = input.theme_palette.as_deref() {
        super::themes::validate_palette(&runtime.data_dir, palette)?;
    }

    let launch = app.autolaunch();
    if let Some(enabled) = input.autostart
        && launch.is_enabled().ok() != Some(enabled)
    {
        let toggled = if enabled { launch.enable() } else { launch.disable() };
        if let Err(err) = toggled {
            debug_log(&format!("autostart toggle error: {err}"));
            runtime.record_diagnostic("autostart", "autostart_failed", &err.to_string());
            return Err(UiError::new(
                "autostart_failed",
                "Не удалось переключить автозапуск в настройках системы",
            ));
        }
    }

    let previous_hotkey = runtime.prefs.lock().unwrap().hotkey.clone();
    let current_hotkey = runtime.hotkey.lock().unwrap().clone();
    let hotkey_state = match input.hotkey.as_deref() {
        Some(requested)
            if requested.trim() != previous_hotkey
                || current_hotkey.active.as_deref() != Some(previous_hotkey.as_str())
                || current_hotkey.conflict.is_some() =>
        {
            apply_hotkey(&app, &runtime, requested)?
        }
        _ => current_hotkey,
    };

    let widget_changed = input.widget_enabled.is_some() || input.widget_size.is_some();
    let updated = {
        let mut current = runtime.prefs.lock().unwrap();
        let mut prefs = current.clone();
        input.apply_to(&mut prefs, hotkey_state.conflict.is_none());
        save_prefs(&runtime.data_dir, &prefs)?;
        *current = prefs.clone();
        prefs
    };

    super::window::apply_surface_effects_for_app(&app, &updated);
    #[cfg(target_os = "macos")]
    super::themes::sync_widget_appearance(&updated, &super::themes::build_theme_catalog(&runtime.data_dir));
    if widget_changed {
        if updated.widget_enabled {
            show_widget(&app);
        } else {
            hide_widget(&app);
        }
    }
    emit_surfaces(&app, "tray://prefs", json!(updated));
    emit_surfaces(&app, "tray://hotkey", json!(hotkey_state));

    Ok(json!({
        "prefs": updated,
        "hotkey": hotkey_state,
        "autostart_enabled": launch.is_enabled().unwrap_or(updated.autostart),
    }))
}

#[tauri::command]
pub fn ui_tray_show_popover(app: AppHandle, suggestion_id: Option<String>) {
    match suggestion_id {
        Some(id) => super::window::show_card_in_popover(&app, id),
        None => show_popover(&app, None),
    }
}

#[tauri::command]
pub fn ui_tray_open_settings(app: AppHandle, tab: Option<String>) {
    hide_popover(&app);
    show_settings(&app, tab.as_deref());
}

#[tauri::command]
pub fn ui_tray_hide_settings(app: AppHandle) {
    hide_settings(&app);
}

#[tauri::command]
pub fn ui_tray_diagnostics(runtime: State<'_, TrayRuntime>) -> Value {
    json!({ "entries": runtime.diagnostics_snapshot() })
}

#[tauri::command]
pub fn ui_tray_record_diagnostic(runtime: State<'_, TrayRuntime>, source: String, code: String, detail: String) {
    runtime.record_diagnostic(&source, &code, &detail);
}

#[tauri::command]
pub fn ui_tray_clear_diagnostics(runtime: State<'_, TrayRuntime>) {
    runtime.clear_diagnostics();
}

#[tauri::command]
pub fn ui_tray_set_widget_visible(
    app: AppHandle,
    runtime: State<'_, TrayRuntime>,
    visible: bool,
) -> Result<Value, UiError> {
    let updated = set_widget_enabled(&app, &runtime, visible)?;
    Ok(json!(updated))
}

#[tauri::command]
pub fn ui_tray_set_pinned(runtime: State<'_, TrayRuntime>, pinned: bool) {
    runtime.set_settings_pinned(pinned);
}

#[tauri::command]
pub fn ui_tray_open_url(app: AppHandle, runtime: State<'_, TrayRuntime>, url: String) -> Result<(), UiError> {
    let clean = validate_external_url(&url)?;
    app.opener().open_url(clean, None::<&str>).map_err(|e| {
        debug_log(&format!("open_url failed: {e}"));
        runtime.record_diagnostic("opener", "open_url_failed", &e.to_string());
        UiError::new("open_url_failed", "Не удалось открыть ссылку в браузере")
    })
}

#[tauri::command]
pub fn ui_tray_hide(app: AppHandle) {
    hide_popover(&app);
}

#[tauri::command]
pub async fn ui_tray_action_gate(
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    input: ActionGateInput,
) -> Result<Value, UiError> {
    let (provider, command, payload) = build_action_gate_request(&input)?;
    controller
        .direct_command(provider, command, payload)
        .await
        .inspect_err(|err| {
            runtime.record_diagnostic("action_gate", &err.code, &err.message);
        })
}

#[derive(Debug, Deserialize)]
pub struct SourceCommentInput {
    pub source_kind: String,
    pub target: String,
    pub body: String,
    pub confirmed: bool,
    pub preview_token: Option<String>,
    pub content_hash: Option<String>,
}

#[tauri::command]
pub async fn ui_tray_source_comment(
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    input: SourceCommentInput,
) -> Result<Value, UiError> {
    if !input.confirmed {
        return Err(UiError::new(
            "confirmation_required",
            "Для отправки комментария требуется явное подтверждение",
        ));
    }
    let action_kind = if input.source_kind == "jira" {
        "issue_comment".to_string()
    } else {
        "mr_comment".to_string()
    };
    let gate_input = ActionGateInput {
        source_kind: input.source_kind,
        action_kind,
        operation: "confirm".to_string(),
        target: input.target,
        body: Some(input.body),
        preview_token: input.preview_token,
        content_hash: input.content_hash,
        ..ActionGateInput::default()
    };
    ui_tray_action_gate(controller, runtime, gate_input).await
}

#[tauri::command]
pub async fn ui_tray_gitlab_react(
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
    mr_url: String,
    emoji: String,
    confirmed: bool,
    preview_token: Option<String>,
    content_hash: Option<String>,
) -> Result<Value, UiError> {
    if !confirmed {
        return Err(UiError::new(
            "confirmation_required",
            "Для отправки реакции требуется явное подтверждение",
        ));
    }
    let input = ActionGateInput {
        source_kind: "gitlab".to_string(),
        action_kind: "mr_react".to_string(),
        operation: "confirm".to_string(),
        target: mr_url,
        emoji: Some(emoji),
        preview_token,
        content_hash,
        ..ActionGateInput::default()
    };
    ui_tray_action_gate(controller, runtime, input).await
}

//! Work source projections and Tauri IPC commands for Sentry, Mail+Calendar, and Telegram.

use std::sync::atomic::Ordering;

use serde::Deserialize;
use serde_json::{Map, Value, json};
use tauri::{AppHandle, State};

use super::{TrayRuntime, emit_surfaces, play_urgent_sound_if_enabled, update_presence_from_feed};
use crate::ui::UiError;
use crate::ui::controller::Controller;
use crate::ui::credential_v2;

const MAX_SECRET_BYTES: usize = 16_384;
const DEFAULT_IMAP_PORT: u64 = 993;
const DEFAULT_IMAP_FOLDER: &str = "INBOX";
const DEFAULT_MEETING_LEAD_MINUTES: u64 = 30;
const DEFAULT_TELEGRAM_SESSION_NAME: &str = "serafima_readonly";

#[derive(Debug, Deserialize)]
pub struct SentrySaveInput {
    pub base_url: String,
    pub organization: String,
    #[serde(default)]
    pub projects: Vec<String>,
    pub poll_interval_seconds: u32,
    pub write_enabled: bool,
    pub ca_file: Option<String>,
    pub settings_revision: String,
    pub token: Option<String>,
    pub token_revision: String,
}

#[derive(Debug, Deserialize)]
pub struct MailCalendarSaveInput {
    pub caldav_enabled: bool,
    pub caldav_url: Option<String>,
    pub caldav_username: Option<String>,
    pub imap_enabled: bool,
    pub imap_host: Option<String>,
    pub imap_port: u16,
    pub imap_use_ssl: bool,
    pub imap_username: Option<String>,
    pub imap_folder: String,
    #[serde(default)]
    pub important_senders: Vec<String>,
    pub meeting_lead_minutes: u16,
    pub poll_interval_seconds: u32,
    pub ca_file: Option<String>,
    pub settings_revision: String,
    pub secret: Option<String>,
    pub token_revision: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(untagged)]
pub enum TelegramChatId {
    Text(String),
    Number(i64),
}

impl TelegramChatId {
    fn as_trimmed_string(&self) -> String {
        match self {
            Self::Text(value) => value.trim().to_string(),
            Self::Number(value) => value.to_string(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct TelegramAllowedChat {
    pub chat_id: TelegramChatId,
    pub mode: String,
    #[serde(default)]
    pub title: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct TelegramFullSaveInput {
    #[serde(default)]
    pub api_id: Option<i64>,
    pub session_backend: String,
    pub session_name: String,
    #[serde(default)]
    pub backend_dsn: Option<String>,
    pub poll_interval_seconds: u32,
    #[serde(default)]
    pub mention_handles: Vec<String>,
    #[serde(default)]
    pub allowed_chats: Vec<TelegramAllowedChat>,
    pub settings_revision: String,
    #[serde(default)]
    pub session_secret: Option<String>,
    pub token_revision: String,
}

fn string_list_from(value: Option<&Value>) -> Vec<String> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(Value::as_str)
                .map(str::trim)
                .filter(|item| !item.is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

fn clean_string_list(items: &[String]) -> Vec<String> {
    items
        .iter()
        .map(|item| item.trim())
        .filter(|item| !item.is_empty())
        .map(str::to_string)
        .collect()
}

fn allowed_chat_to_json(chat: &TelegramAllowedChat) -> Value {
    let mut obj = Map::new();
    obj.insert("chat_id".to_string(), Value::String(chat.chat_id.as_trimmed_string()));
    obj.insert("mode".to_string(), Value::String(chat.mode.trim().to_string()));
    if let Some(title) = chat.title.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        obj.insert("title".to_string(), Value::String(title.to_string()));
    }
    Value::Object(obj)
}

fn allowed_chats_from(value: Option<&Value>) -> Vec<Value> {
    value
        .and_then(Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(|entry| {
                    let obj = entry.as_object()?;
                    let chat_id = match obj.get("chat_id")? {
                        Value::String(text) => text.trim().to_string(),
                        Value::Number(num) => num.to_string(),
                        _ => return None,
                    };
                    if chat_id.is_empty() {
                        return None;
                    }
                    let mode = obj.get("mode").and_then(Value::as_str)?.trim().to_string();
                    let mut out = Map::new();
                    out.insert("chat_id".to_string(), Value::String(chat_id));
                    out.insert("mode".to_string(), Value::String(mode));
                    if let Some(title) = obj
                        .get("title")
                        .and_then(Value::as_str)
                        .map(str::trim)
                        .filter(|s| !s.is_empty())
                    {
                        out.insert("title".to_string(), Value::String(title.to_string()));
                    }
                    Some(Value::Object(out))
                })
                .collect()
        })
        .unwrap_or_default()
}

pub(crate) fn sentry_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => json!({
            "available": true,
            "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
            "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
            "token_configured": val.get("token_configured").and_then(Value::as_bool).unwrap_or(false),
            "base_url": val.get("base_url").and_then(Value::as_str),
            "ca_file": val.get("ca_file").and_then(Value::as_str),
            "organization": val.get("organization").and_then(Value::as_str).unwrap_or(""),
            "projects": string_list_from(val.get("projects")),
            "poll_interval_seconds": val.get("poll_interval_seconds").and_then(Value::as_u64).unwrap_or(0),
            "write_enabled": val.get("write_enabled").and_then(Value::as_bool).unwrap_or(false),
            "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("n1"),
            "settings_revision": val.get("settings_revision").and_then(Value::as_str).unwrap_or("s1"),
            "error": Value::Null,
        }),
        Err(err) => json!({
            "available": false,
            "managed": false,
            "configured": false,
            "token_configured": false,
            "base_url": Value::Null,
            "ca_file": Value::Null,
            "organization": "",
            "projects": [],
            "poll_interval_seconds": 0,
            "write_enabled": false,
            "token_revision": "n1",
            "settings_revision": "s1",
            "error": err.message,
        }),
    }
}

pub(crate) fn mail_calendar_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => json!({
            "available": true,
            "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
            "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
            "caldav_configured": val.get("caldav_configured").and_then(Value::as_bool).unwrap_or(false),
            "imap_configured": val.get("imap_configured").and_then(Value::as_bool).unwrap_or(false),
            "token_configured": val.get("token_configured").and_then(Value::as_bool).unwrap_or(false),
            "caldav_password_configured": val.get("caldav_password_configured").and_then(Value::as_bool).unwrap_or(false),
            "imap_password_configured": val.get("imap_password_configured").and_then(Value::as_bool).unwrap_or(false),
            "caldav_enabled": val.get("caldav_enabled").and_then(Value::as_bool).unwrap_or(true),
            "caldav_url": val.get("caldav_url").and_then(Value::as_str),
            "caldav_username": val.get("caldav_username").and_then(Value::as_str),
            "imap_enabled": val.get("imap_enabled").and_then(Value::as_bool).unwrap_or(false),
            "imap_host": val.get("imap_host").and_then(Value::as_str),
            "imap_port": val.get("imap_port").and_then(Value::as_u64).unwrap_or(DEFAULT_IMAP_PORT),
            "imap_use_ssl": val.get("imap_use_ssl").and_then(Value::as_bool).unwrap_or(true),
            "imap_username": val.get("imap_username").and_then(Value::as_str),
            "imap_folder": val.get("imap_folder").and_then(Value::as_str).unwrap_or(DEFAULT_IMAP_FOLDER),
            "important_senders": string_list_from(val.get("important_senders")),
            "meeting_lead_minutes": val.get("meeting_lead_minutes").and_then(Value::as_u64).unwrap_or(DEFAULT_MEETING_LEAD_MINUTES),
            "poll_interval_seconds": val.get("poll_interval_seconds").and_then(Value::as_u64).unwrap_or(0),
            "ca_file": val.get("ca_file").and_then(Value::as_str),
            "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("m1"),
            "settings_revision": val.get("settings_revision").and_then(Value::as_str).unwrap_or("s1"),
            "error": Value::Null,
        }),
        Err(err) => json!({
            "available": false,
            "managed": false,
            "configured": false,
            "caldav_configured": false,
            "imap_configured": false,
            "token_configured": false,
            "caldav_password_configured": false,
            "imap_password_configured": false,
            "caldav_enabled": false,
            "caldav_url": Value::Null,
            "caldav_username": Value::Null,
            "imap_enabled": false,
            "imap_host": Value::Null,
            "imap_port": DEFAULT_IMAP_PORT,
            "imap_use_ssl": true,
            "imap_username": Value::Null,
            "imap_folder": DEFAULT_IMAP_FOLDER,
            "important_senders": [],
            "meeting_lead_minutes": DEFAULT_MEETING_LEAD_MINUTES,
            "poll_interval_seconds": 0,
            "ca_file": Value::Null,
            "token_revision": "m1",
            "settings_revision": "s1",
            "error": err.message,
        }),
    }
}

pub(crate) fn telegram_full_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => {
            let mut out = json!({
                "available": true,
                "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
                "read_only": val.get("read_only").and_then(Value::as_bool).unwrap_or(true),
                "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
                "token_configured": val.get("token_configured").and_then(Value::as_bool).unwrap_or(false),
                "api_hash_configured": val.get("api_hash_configured").and_then(Value::as_bool).unwrap_or(false),
                "session_configured": val.get("session_configured").and_then(Value::as_bool).unwrap_or(false),
                "api_id": val.get("api_id").and_then(Value::as_i64),
                "session_backend": val.get("session_backend").and_then(Value::as_str).unwrap_or("sqlite"),
                "session_name": val.get("session_name").and_then(Value::as_str).unwrap_or(DEFAULT_TELEGRAM_SESSION_NAME),
                "backend_dsn_configured": val.get("backend_dsn_configured").and_then(Value::as_bool).unwrap_or(false),
                "poll_interval_seconds": val.get("poll_interval_seconds").and_then(Value::as_u64).unwrap_or(0),
                "mention_handles": string_list_from(val.get("mention_handles")),
                "allowed_chats": allowed_chats_from(val.get("allowed_chats")),
                "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("t1"),
                "settings_revision": val.get("settings_revision").and_then(Value::as_str).unwrap_or("s1"),
            });
            if let Some(warning) = val
                .get("session_warning")
                .and_then(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
            {
                out["session_warning"] = Value::String(warning.to_string());
            }
            out
        }
        Err(err) => json!({ "error": err }),
    }
}

pub(crate) fn build_sentry_settings_payload(input: &SentrySaveInput) -> Value {
    json!({
        "base_url": input.base_url.trim(),
        "organization": input.organization.trim(),
        "projects": clean_string_list(&input.projects),
        "poll_interval_seconds": input.poll_interval_seconds.min(3600),
        "write_enabled": input.write_enabled,
        "ca_file": input.ca_file.as_deref().unwrap_or("").trim(),
    })
}

pub(crate) fn build_mail_calendar_settings_payload(input: &MailCalendarSaveInput) -> Value {
    let folder = input.imap_folder.trim();
    let imap_folder = if folder.is_empty() { DEFAULT_IMAP_FOLDER } else { folder };
    json!({
        "caldav_enabled": input.caldav_enabled,
        "caldav_url": input.caldav_url.as_deref().unwrap_or("").trim(),
        "caldav_username": input.caldav_username.as_deref().unwrap_or("").trim(),
        "imap_enabled": input.imap_enabled,
        "imap_host": input.imap_host.as_deref().unwrap_or("").trim(),
        "imap_port": input.imap_port,
        "imap_use_ssl": input.imap_use_ssl,
        "imap_username": input.imap_username.as_deref().unwrap_or("").trim(),
        "imap_folder": imap_folder,
        "important_senders": clean_string_list(&input.important_senders),
        "meeting_lead_minutes": input.meeting_lead_minutes,
        "poll_interval_seconds": input.poll_interval_seconds.min(3600),
        "ca_file": input.ca_file.as_deref().unwrap_or("").trim(),
    })
}

pub(crate) fn build_telegram_settings_payload(input: &TelegramFullSaveInput) -> Value {
    let session_name = input.session_name.trim();
    let clean_session_name = if session_name.is_empty() {
        DEFAULT_TELEGRAM_SESSION_NAME
    } else {
        session_name
    };
    let mut payload = Map::new();
    payload.insert("api_id".to_string(), json!(input.api_id.unwrap_or(0)));
    payload.insert(
        "session_backend".to_string(),
        Value::String(input.session_backend.trim().to_string()),
    );
    payload.insert(
        "session_name".to_string(),
        Value::String(clean_session_name.to_string()),
    );
    if let Some(dsn) = input.backend_dsn.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
        payload.insert("backend_dsn".to_string(), Value::String(dsn.to_string()));
    }
    payload.insert(
        "poll_interval_seconds".to_string(),
        json!(input.poll_interval_seconds.min(3600)),
    );
    payload.insert(
        "mention_handles".to_string(),
        json!(clean_string_list(&input.mention_handles)),
    );
    payload.insert(
        "allowed_chats".to_string(),
        Value::Array(input.allowed_chats.iter().map(allowed_chat_to_json).collect()),
    );
    Value::Object(payload)
}

struct WorkSourceSpec {
    instance: &'static str,
    credential_id: &'static str,
    project: fn(Result<Value, UiError>) -> Value,
}

const SENTRY_SPEC: WorkSourceSpec = WorkSourceSpec {
    instance: "sentry",
    credential_id: "sentry.token",
    project: sentry_source_from,
};

const MAIL_CALENDAR_SPEC: WorkSourceSpec = WorkSourceSpec {
    instance: "mail_calendar",
    credential_id: "mail_calendar.secret",
    project: mail_calendar_source_from,
};

const TELEGRAM_SPEC: WorkSourceSpec = WorkSourceSpec {
    instance: "telegram",
    credential_id: "telegram.session",
    project: telegram_full_source_from,
};

async fn save_work_source(
    app: &AppHandle,
    controller: &Controller,
    spec: WorkSourceSpec,
    secret: Option<&str>,
    token_revision: &str,
    settings_payload: Value,
    settings_revision: &str,
) -> Result<Value, UiError> {
    if let Some(clean_secret) = secret.map(str::trim).filter(|s| !s.is_empty()) {
        controller
            .direct_credential_mutate_v2(
                spec.instance,
                spec.credential_id,
                MAX_SECRET_BYTES,
                credential_v2::Operation::Replace,
                token_revision,
                Some(clean_secret.to_string()),
            )
            .await?;
    }
    controller
        .direct_command_with_revision(spec.instance, "update_settings", settings_payload, settings_revision)
        .await?;
    let conn = controller.direct_query(spec.instance, "connection", json!({})).await?;
    let out = (spec.project)(Ok(conn));
    emit_surfaces(app, "tray://sources-changed", json!({ "source": spec.instance }));
    Ok(out)
}

async fn remove_work_source_secret(
    app: &AppHandle,
    controller: &Controller,
    spec: WorkSourceSpec,
    token_revision: &str,
) -> Result<Value, UiError> {
    controller
        .direct_credential_mutate_v2(
            spec.instance,
            spec.credential_id,
            MAX_SECRET_BYTES,
            credential_v2::Operation::Remove,
            token_revision,
            None,
        )
        .await?;
    let conn = controller.direct_query(spec.instance, "connection", json!({})).await?;
    let out = (spec.project)(Ok(conn));
    emit_surfaces(app, "tray://sources-changed", json!({ "source": spec.instance }));
    Ok(out)
}

async fn poll_work_source(
    app: &AppHandle,
    controller: &Controller,
    runtime: &TrayRuntime,
    instance: &str,
) -> Result<Value, UiError> {
    let poll = controller.direct_command(instance, "poll_now", json!({})).await?;
    let feed = controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await?;
    runtime.connected.store(true, Ordering::Relaxed);
    update_presence_from_feed(runtime, &feed);
    play_urgent_sound_if_enabled(runtime, &feed);
    emit_surfaces(app, "tray://feed", feed.clone());
    Ok(json!({ "poll": poll, "feed": feed }))
}

#[tauri::command]
pub async fn ui_tray_sentry_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: SentrySaveInput,
) -> Result<Value, UiError> {
    let payload = build_sentry_settings_payload(&input);
    save_work_source(
        &app,
        &controller,
        SENTRY_SPEC,
        input.token.as_deref(),
        &input.token_revision,
        payload,
        &input.settings_revision,
    )
    .await
}

#[tauri::command]
pub async fn ui_tray_sentry_remove_token(
    app: AppHandle,
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    remove_work_source_secret(&app, &controller, SENTRY_SPEC, &token_revision).await
}

#[tauri::command]
pub async fn ui_tray_sentry_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.direct_query("sentry", "connection_check", json!({})).await
}

#[tauri::command]
pub async fn ui_tray_sentry_poll(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
) -> Result<Value, UiError> {
    poll_work_source(&app, &controller, &runtime, "sentry").await
}

#[tauri::command]
pub async fn ui_tray_mail_calendar_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: MailCalendarSaveInput,
) -> Result<Value, UiError> {
    let payload = build_mail_calendar_settings_payload(&input);
    save_work_source(
        &app,
        &controller,
        MAIL_CALENDAR_SPEC,
        input.secret.as_deref(),
        &input.token_revision,
        payload,
        &input.settings_revision,
    )
    .await
}

#[tauri::command]
pub async fn ui_tray_mail_calendar_remove_secret(
    app: AppHandle,
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    remove_work_source_secret(&app, &controller, MAIL_CALENDAR_SPEC, &token_revision).await
}

#[tauri::command]
pub async fn ui_tray_mail_calendar_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller
        .direct_query("mail_calendar", "connection_check", json!({}))
        .await
}

#[tauri::command]
pub async fn ui_tray_mail_calendar_poll(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
) -> Result<Value, UiError> {
    poll_work_source(&app, &controller, &runtime, "mail_calendar").await
}

#[tauri::command]
pub async fn ui_tray_telegram_full_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: TelegramFullSaveInput,
) -> Result<Value, UiError> {
    let payload = build_telegram_settings_payload(&input);
    save_work_source(
        &app,
        &controller,
        TELEGRAM_SPEC,
        input.session_secret.as_deref(),
        &input.token_revision,
        payload,
        &input.settings_revision,
    )
    .await
}

#[tauri::command]
pub async fn ui_tray_telegram_remove_session(
    app: AppHandle,
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    remove_work_source_secret(&app, &controller, TELEGRAM_SPEC, &token_revision).await
}

#[tauri::command]
pub async fn ui_tray_telegram_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.direct_query("telegram", "connection_check", json!({})).await
}

#[tauri::command]
pub async fn ui_tray_telegram_poll(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
) -> Result<Value, UiError> {
    poll_work_source(&app, &controller, &runtime, "telegram").await
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sentry_source_from_maps_ok_and_error() {
        let ok = sentry_source_from(Ok(json!({
            "managed": true,
            "configured": true,
            "token_configured": true,
            "base_url": "https://sentry.example.org",
            "ca_file": "/etc/ssl/corp.pem",
            "organization": "acme",
            "projects": ["api", "  ", "web"],
            "poll_interval_seconds": 300,
            "write_enabled": true,
            "token_revision": "n3",
            "settings_revision": "s4",
        })));
        assert_eq!(ok["available"], true);
        assert_eq!(ok["managed"], true);
        assert_eq!(ok["configured"], true);
        assert_eq!(ok["token_configured"], true);
        assert_eq!(ok["base_url"], "https://sentry.example.org");
        assert_eq!(ok["ca_file"], "/etc/ssl/corp.pem");
        assert_eq!(ok["organization"], "acme");
        assert_eq!(ok["projects"], json!(["api", "web"]));
        assert_eq!(ok["poll_interval_seconds"], 300);
        assert_eq!(ok["write_enabled"], true);
        assert_eq!(ok["token_revision"], "n3");
        assert_eq!(ok["settings_revision"], "s4");
        assert!(ok["error"].is_null());

        let err = sentry_source_from(Err(UiError::new("disconnected", "Нет связи")));
        assert_eq!(err["available"], false);
        assert_eq!(err["configured"], false);
        assert_eq!(err["token_revision"], "n1");
        assert_eq!(err["settings_revision"], "s1");
        assert_eq!(err["projects"], json!([]));
        assert_eq!(err["error"], "Нет связи");
    }

    #[test]
    fn mail_calendar_source_from_maps_ok_and_error() {
        let ok = mail_calendar_source_from(Ok(json!({
            "managed": true,
            "configured": true,
            "caldav_configured": true,
            "imap_configured": false,
            "token_configured": true,
            "caldav_password_configured": true,
            "imap_password_configured": false,
            "caldav_enabled": true,
            "caldav_url": "https://cal.example.org/dav",
            "caldav_username": "alice",
            "imap_enabled": false,
            "imap_host": null,
            "imap_port": 993,
            "imap_use_ssl": true,
            "imap_username": null,
            "imap_folder": "INBOX",
            "important_senders": ["ceo@example.org", ""],
            "meeting_lead_minutes": 15,
            "poll_interval_seconds": 120,
            "ca_file": null,
            "token_revision": "m2",
            "settings_revision": "s3",
        })));
        assert_eq!(ok["available"], true);
        assert_eq!(ok["caldav_configured"], true);
        assert_eq!(ok["caldav_password_configured"], true);
        assert_eq!(ok["imap_password_configured"], false);
        assert_eq!(ok["imap_port"], 993);
        assert_eq!(ok["important_senders"], json!(["ceo@example.org"]));
        assert_eq!(ok["meeting_lead_minutes"], 15);
        assert_eq!(ok["token_revision"], "m2");
        assert_eq!(ok["settings_revision"], "s3");
        assert!(ok["error"].is_null());

        let err = mail_calendar_source_from(Err(UiError::new("timeout", "Таймаут")));
        assert_eq!(err["available"], false);
        assert_eq!(err["configured"], false);
        assert_eq!(err["imap_port"], 993);
        assert_eq!(err["imap_folder"], "INBOX");
        assert_eq!(err["meeting_lead_minutes"], 30);
        assert_eq!(err["token_revision"], "m1");
        assert_eq!(err["settings_revision"], "s1");
        assert_eq!(err["error"], "Таймаут");
    }

    #[test]
    fn telegram_full_source_from_maps_ok_without_error_key_and_preserves_err_shape() {
        let ok = telegram_full_source_from(Ok(json!({
            "managed": true,
            "read_only": true,
            "configured": true,
            "token_configured": true,
            "api_hash_configured": true,
            "session_configured": true,
            "api_id": 123456,
            "session_backend": "sqlite",
            "session_name": "serafima_readonly",
            "backend_dsn_configured": false,
            "poll_interval_seconds": 60,
            "mention_handles": ["@alice"],
            "allowed_chats": [
                { "chat_id": -100123456, "mode": "urgent", "title": "Ops" },
                { "chat_id": "@team_chat", "mode": "digest", "title": "   " }
            ],
            "token_revision": "t2",
            "settings_revision": "s5",
            "session_warning": "Используй отдельную сессию",
        })));
        let obj = ok.as_object().unwrap();
        assert!(!obj.contains_key("error"));
        assert_eq!(obj["available"], true);
        assert_eq!(obj["managed"], true);
        assert_eq!(obj["configured"], true);
        assert_eq!(obj["api_id"], 123456);
        assert_eq!(obj["session_backend"], "sqlite");
        assert_eq!(obj["token_revision"], "t2");
        assert_eq!(obj["settings_revision"], "s5");
        assert_eq!(obj["session_warning"], "Используй отдельную сессию");
        assert_eq!(
            obj["allowed_chats"],
            json!([
                { "chat_id": "-100123456", "mode": "urgent", "title": "Ops" },
                { "chat_id": "@team_chat", "mode": "digest" }
            ])
        );

        let err = telegram_full_source_from(Err(UiError::new("disconnected", "Нет связи")));
        assert_eq!(err["error"]["code"], "disconnected");
        assert_eq!(err["error"]["message"], "Нет связи");
    }

    #[test]
    fn settings_payload_builders_match_plugin_ui_toml_schemas() {
        let sentry_payload = build_sentry_settings_payload(&SentrySaveInput {
            base_url: "  https://sentry.example.org/ ".into(),
            organization: " acme ".into(),
            projects: vec![" api ".into(), "".into(), "web".into()],
            poll_interval_seconds: 9000,
            write_enabled: false,
            ca_file: None,
            settings_revision: "s1".into(),
            token: None,
            token_revision: "n1".into(),
        });
        assert_eq!(
            sentry_payload,
            json!({
                "base_url": "https://sentry.example.org/",
                "organization": "acme",
                "projects": ["api", "web"],
                "poll_interval_seconds": 3600,
                "write_enabled": false,
                "ca_file": "",
            })
        );

        let mail_payload = build_mail_calendar_settings_payload(&MailCalendarSaveInput {
            caldav_enabled: true,
            caldav_url: Some(" https://cal.example.org/dav ".into()),
            caldav_username: None,
            imap_enabled: false,
            imap_host: None,
            imap_port: 993,
            imap_use_ssl: true,
            imap_username: None,
            imap_folder: "   ".into(),
            important_senders: vec![" boss@example.org ".into(), "".into()],
            meeting_lead_minutes: 30,
            poll_interval_seconds: 300,
            ca_file: None,
            settings_revision: "s1".into(),
            secret: None,
            token_revision: "m1".into(),
        });
        assert_eq!(
            mail_payload,
            json!({
                "caldav_enabled": true,
                "caldav_url": "https://cal.example.org/dav",
                "caldav_username": "",
                "imap_enabled": false,
                "imap_host": "",
                "imap_port": 993,
                "imap_use_ssl": true,
                "imap_username": "",
                "imap_folder": "INBOX",
                "important_senders": ["boss@example.org"],
                "meeting_lead_minutes": 30,
                "poll_interval_seconds": 300,
                "ca_file": "",
            })
        );

        let tg_input: TelegramFullSaveInput = serde_json::from_value(json!({
            "api_id": null,
            "session_backend": "sqlite",
            "session_name": "  ",
            "backend_dsn": null,
            "poll_interval_seconds": 120,
            "mention_handles": [" @alice ", ""],
            "allowed_chats": [
                { "chat_id": -100999, "mode": "urgent", "title": " Alerts " },
                { "chat_id": "@ops", "mode": "digest", "title": "" }
            ],
            "settings_revision": "s1",
            "session_secret": null,
            "token_revision": "t1"
        }))
        .unwrap();
        let tg_payload = build_telegram_settings_payload(&tg_input);
        let tg_obj = tg_payload.as_object().unwrap();
        assert_eq!(tg_obj["api_id"], 0);
        assert_eq!(tg_obj["session_backend"], "sqlite");
        assert_eq!(tg_obj["session_name"], "serafima_readonly");
        assert!(!tg_obj.contains_key("backend_dsn"));
        assert_eq!(tg_obj["poll_interval_seconds"], 120);
        assert_eq!(tg_obj["mention_handles"], json!(["@alice"]));
        assert_eq!(
            tg_obj["allowed_chats"],
            json!([
                { "chat_id": "-100999", "mode": "urgent", "title": "Alerts" },
                { "chat_id": "@ops", "mode": "digest" }
            ])
        );

        let tg_with_dsn = build_telegram_settings_payload(&TelegramFullSaveInput {
            api_id: Some(777),
            session_backend: "redisthon".into(),
            session_name: "prod_ro".into(),
            backend_dsn: Some(" redis://127.0.0.1:6379/0 ".into()),
            poll_interval_seconds: 60,
            mention_handles: vec![],
            allowed_chats: vec![],
            settings_revision: "s1".into(),
            session_secret: None,
            token_revision: "t1".into(),
        });
        assert_eq!(tg_with_dsn["api_id"], 777);
        assert_eq!(tg_with_dsn["backend_dsn"], "redis://127.0.0.1:6379/0");
    }
}

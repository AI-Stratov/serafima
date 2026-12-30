//! Source connection status projections and credential/settings mutations for tray UI.

use std::sync::atomic::Ordering;

use serde::Deserialize;
use serde_json::{Value, json};
use tauri::{AppHandle, State};

use super::{TrayRuntime, emit_surfaces, play_urgent_sound_if_enabled, update_presence_from_feed};
use crate::ui::UiError;
use crate::ui::bindings::CatalogState;
use crate::ui::controller::Controller;
use crate::ui::{credential_v2, credentials, journal};

const MAX_SECRET_BYTES: usize = 16_384;

#[derive(Debug, Deserialize)]
pub struct JiraSaveInput {
    pub base_url: String,
    pub poll_jql: String,
    pub poll_interval_seconds: u32,
    pub ca_file: Option<String>,
    pub settings_revision: String,
    pub token: Option<String>,
    pub token_revision: String,
}

#[derive(Debug, Deserialize)]
pub struct ConfluenceSaveInput {
    pub base_url: String,
    pub default_space: Option<String>,
    pub ca_file: Option<String>,
    pub settings_revision: String,
    pub token: Option<String>,
    pub token_revision: String,
}

#[derive(Debug, Deserialize)]
pub struct VoiceSaveInput {
    pub stt_url: String,
    pub stt_model: Option<String>,
    pub stt_language: Option<String>,
    pub tts_url: Option<String>,
    pub tts_model: Option<String>,
    pub tts_voice: Option<String>,
    pub ws_enabled: bool,
    pub port: u16,
    pub persona_name: Option<String>,
    pub settings_revision: String,
    pub stt_token: Option<String>,
    pub token_revision: String,
}

fn watch_url_from(w: &Value) -> Option<String> {
    if let Some(url) = w
        .get("url")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        return Some(url.to_string());
    }
    let project = w.get("project")?;
    let base = project
        .get("instance_url")
        .and_then(Value::as_str)?
        .trim()
        .trim_end_matches('/');
    let path = project
        .get("path_with_namespace")
        .and_then(Value::as_str)?
        .trim()
        .trim_start_matches('/');
    if base.is_empty() || path.is_empty() {
        return None;
    }
    Some(format!("{base}/{path}"))
}

pub(crate) fn gitlab_source_from(conn: Result<Value, UiError>, watch: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => {
            let watch_val = match watch {
                Ok(w) => json!({
                    "available": true,
                    "enabled": w.get("enabled").and_then(Value::as_bool).unwrap_or(false),
                    "url": watch_url_from(&w),
                    "projects": w.get("projects"),
                    "auto_publish": w.get("auto_publish").and_then(Value::as_bool).unwrap_or(false),
                    "discover_account": w.get("discover_account").and_then(Value::as_bool).unwrap_or(false),
                    "awaiting_confirmation": w.get("awaiting_confirmation"),
                    "resource_revision": w.get("resource_revision").and_then(Value::as_str).unwrap_or("gw1"),
                    "account": w.get("account"),
                    "reason_code": w.get("reason_code").and_then(Value::as_str),
                }),
                Err(_) => json!({ "available": false }),
            };
            json!({
                "available": true,
                "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
                "instance_url": val.get("instance_url").and_then(Value::as_str),
                "resource_revision": val.get("resource_revision").and_then(Value::as_str).unwrap_or("g1"),
                "watch": watch_val,
                "error": Value::Null,
            })
        }
        Err(err) => json!({
            "available": false,
            "configured": false,
            "instance_url": Value::Null,
            "resource_revision": "g1",
            "watch": { "available": false },
            "error": err.message,
        }),
    }
}

pub(crate) fn jira_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => json!({
            "available": true,
            "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
            "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
            "token_configured": val.get("token_configured").and_then(Value::as_bool).unwrap_or(false),
            "base_url": val.get("base_url").and_then(Value::as_str),
            "ca_file": val.get("ca_file").and_then(Value::as_str),
            "poll_jql": val.get("poll_jql").and_then(Value::as_str).unwrap_or(""),
            "poll_interval_seconds": val.get("poll_interval_seconds").and_then(Value::as_u64).unwrap_or(0),
            "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("j1"),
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
            "poll_jql": "",
            "poll_interval_seconds": 0,
            "token_revision": "j1",
            "settings_revision": "s1",
            "error": err.message,
        }),
    }
}

pub(crate) fn confluence_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => json!({
            "available": true,
            "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
            "configured": val.get("configured").and_then(Value::as_bool).unwrap_or(false),
            "token_configured": val.get("token_configured").and_then(Value::as_bool).unwrap_or(false),
            "base_url": val.get("base_url").and_then(Value::as_str),
            "ca_file": val.get("ca_file").and_then(Value::as_str),
            "default_space": val.get("default_space").and_then(Value::as_str),
            "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("c1"),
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
            "default_space": Value::Null,
            "token_revision": "c1",
            "settings_revision": "s1",
            "error": err.message,
        }),
    }
}

pub(crate) fn voice_source_from(conn: Result<Value, UiError>) -> Value {
    match conn {
        Ok(val) => json!({
            "available": true,
            "managed": val.get("managed").and_then(Value::as_bool).unwrap_or(false),
            "stt_configured": val.get("stt_configured").and_then(Value::as_bool).unwrap_or(false),
            "tts_configured": val.get("tts_configured").and_then(Value::as_bool).unwrap_or(false),
            "stt_token_configured": val.get("stt_token_configured").and_then(Value::as_bool).unwrap_or(false),
            "stt_url": val.get("stt_url").and_then(Value::as_str),
            "stt_model": val.get("stt_model").and_then(Value::as_str).unwrap_or("whisper-1"),
            "stt_language": val.get("stt_language").and_then(Value::as_str).unwrap_or("ru"),
            "tts_url": val.get("tts_url").and_then(Value::as_str),
            "tts_model": val.get("tts_model").and_then(Value::as_str).unwrap_or("tts-1"),
            "tts_voice": val.get("tts_voice").and_then(Value::as_str).unwrap_or("alloy"),
            "ws_enabled": val.get("ws_enabled").and_then(Value::as_bool).unwrap_or(false),
            "listening": val.get("listening").and_then(Value::as_bool).unwrap_or(false),
            "port": val.get("port").and_then(Value::as_u64).unwrap_or(0),
            "ws_path": val.get("ws_path").and_then(Value::as_str).unwrap_or("/stackchan/v1/ws"),
            "persona_name": val.get("persona_name").and_then(Value::as_str).unwrap_or("Серафима"),
            "connected_clients": val.get("connected_clients").and_then(Value::as_u64).unwrap_or(0),
            "token_revision": val.get("token_revision").and_then(Value::as_str).unwrap_or("v1"),
            "settings_revision": val.get("settings_revision").and_then(Value::as_str).unwrap_or("s1"),
            "error": Value::Null,
        }),
        Err(err) => json!({
            "available": false,
            "managed": false,
            "stt_configured": false,
            "tts_configured": false,
            "stt_token_configured": false,
            "stt_url": Value::Null,
            "stt_model": "whisper-1",
            "stt_language": "ru",
            "tts_url": Value::Null,
            "tts_model": "tts-1",
            "tts_voice": "alloy",
            "ws_enabled": false,
            "listening": false,
            "port": 0,
            "ws_path": "/stackchan/v1/ws",
            "persona_name": "Серафима",
            "connected_clients": 0,
            "token_revision": "v1",
            "settings_revision": "s1",
            "error": err.message,
        }),
    }
}

const CONNECTION_QUERY: &str = "connection";
const WATCH_QUERY: &str = "watch_status";

pub(super) fn publishes_query(catalog: &CatalogState, instance_id: &str, query: &str) -> bool {
    match catalog.value.get("ui_queries") {
        None => catalog.instance_ids.iter().any(|id| id == instance_id),
        Some(rows) => rows.as_array().is_some_and(|rows| {
            rows.iter()
                .any(|row| row["instance_id"] == instance_id && row["local_id"] == query)
        }),
    }
}

async fn managed_source_status(
    controller: &Controller,
    catalog: &CatalogState,
    instance: &str,
) -> Option<(String, Value)> {
    if !publishes_query(catalog, instance, CONNECTION_QUERY) {
        return None;
    }
    let read = controller.direct_query(instance, CONNECTION_QUERY, json!({}));
    let (key, value) = match instance {
        "gitlab" => {
            let (connection, watch) = tokio::join!(read, async {
                if publishes_query(catalog, instance, WATCH_QUERY) {
                    controller.direct_query(instance, WATCH_QUERY, json!({})).await
                } else {
                    Err(UiError::new("unavailable", "Наблюдение недоступно."))
                }
            });
            (instance, gitlab_source_from(connection, watch))
        }
        "jira" => (instance, jira_source_from(read.await)),
        "confluence" => (instance, confluence_source_from(read.await)),
        "voice_bridge" => ("voice", voice_source_from(read.await)),
        "sentry" => (instance, super::work_sources::sentry_source_from(read.await)),
        "mail_calendar" => (instance, super::work_sources::mail_calendar_source_from(read.await)),
        super::telegram::INSTANCE => (instance, super::work_sources::telegram_full_source_from(read.await)),
        _ => return None,
    };
    Some((key.to_owned(), value))
}

#[tauri::command]
pub async fn ui_tray_sources_status(controller: State<'_, Controller>) -> Result<Value, UiError> {
    let catalog = controller.catalog_get().await?;
    let entries = futures_util::future::join_all(
        catalog
            .instance_ids
            .iter()
            .map(|id| managed_source_status(&controller, &catalog, id)),
    )
    .await;
    Ok(Value::Object(entries.into_iter().flatten().collect()))
}

#[tauri::command]
pub async fn ui_tray_gitlab_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    base_url: String,
    token: String,
    expected_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_gitlab_credentials(
            credentials::REPLACE,
            json!({
                "request_id": journal::new_request_id(),
                "expected_resource_revision": expected_revision,
                "base_url": base_url.trim(),
                "token": token.trim(),
            }),
        )
        .await?;
    let (gl_conn, gl_watch) = tokio::join!(
        controller.direct_query("gitlab", "connection", json!({})),
        controller.direct_query("gitlab", "watch_status", json!({})),
    );
    let out = gitlab_source_from(Ok(gl_conn?), gl_watch);
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "gitlab" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_gitlab_remove(
    app: AppHandle,
    controller: State<'_, Controller>,
    expected_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_gitlab_credentials(
            credentials::REMOVE,
            json!({
                "request_id": journal::new_request_id(),
                "expected_resource_revision": expected_revision,
            }),
        )
        .await?;
    let (gl_conn, gl_watch) = tokio::join!(
        controller.direct_query("gitlab", "connection", json!({})),
        controller.direct_query("gitlab", "watch_status", json!({})),
    );
    let out = gitlab_source_from(Ok(gl_conn?), gl_watch);
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "gitlab" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_gitlab_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.direct_query("gitlab", "connection_check", json!({})).await
}

#[derive(serde::Deserialize, serde::Serialize)]
pub struct GitLabWatchScope {
    urls: Vec<String>,
    discover_account: bool,
    auto_publish: bool,
}

#[tauri::command]
pub async fn ui_tray_gitlab_confirm(
    controller: State<'_, Controller>,
    inbox_id: String,
    expected_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_command_with_revision(
            "gitlab",
            "watch_confirm",
            json!({"inbox_id": inbox_id}),
            &expected_revision,
        )
        .await
}

#[tauri::command]
pub async fn ui_tray_gitlab_watch(
    controller: State<'_, Controller>,
    enabled: bool,
    url: Option<String>,
    scope: Option<GitLabWatchScope>,
    expected_revision: String,
) -> Result<Value, UiError> {
    let (command, input) = match scope {
        Some(scope) => (
            "watch_configure_scope",
            json!({
                "enabled": enabled, "urls": scope.urls, "discover_account": scope.discover_account, "auto_publish": scope.auto_publish,
            }),
        ),
        None => ("watch_configure", json!({"enabled": enabled, "url": url})),
    };
    controller
        .direct_command_with_revision("gitlab", command, input, &expected_revision)
        .await?;
    let (gl_conn, gl_watch) = tokio::join!(
        controller.direct_query("gitlab", "connection", json!({})),
        controller.direct_query("gitlab", "watch_status", json!({})),
    );
    Ok(gitlab_source_from(Ok(gl_conn?), gl_watch))
}

#[tauri::command]
pub async fn ui_tray_jira_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: JiraSaveInput,
) -> Result<Value, UiError> {
    if let Some(secret) = input.token.map(|s| s.trim().to_string()).filter(|s| !s.is_empty()) {
        controller
            .direct_credential_mutate_v2(
                "jira",
                "jira.token",
                MAX_SECRET_BYTES,
                credential_v2::Operation::Replace,
                &input.token_revision,
                Some(secret),
            )
            .await?;
    }

    controller
        .direct_command_with_revision(
            "jira",
            "update_settings",
            json!({
                "base_url": input.base_url.trim(),
                "poll_jql": input.poll_jql.trim(),
                "poll_interval_seconds": input.poll_interval_seconds.min(3600),
                "ca_file": input.ca_file.as_deref().unwrap_or("").trim(),
            }),
            &input.settings_revision,
        )
        .await?;

    let conn = controller.direct_query("jira", "connection", json!({})).await?;
    let out = jira_source_from(Ok(conn));
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "jira" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_jira_remove_token(
    app: AppHandle,
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_credential_mutate_v2(
            "jira",
            "jira.token",
            MAX_SECRET_BYTES,
            credential_v2::Operation::Remove,
            &token_revision,
            None,
        )
        .await?;
    let conn = controller.direct_query("jira", "connection", json!({})).await?;
    let out = jira_source_from(Ok(conn));
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "jira" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_jira_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.direct_query("jira", "connection_check", json!({})).await
}

#[tauri::command]
pub async fn ui_tray_jira_poll(
    app: AppHandle,
    controller: State<'_, Controller>,
    runtime: State<'_, TrayRuntime>,
) -> Result<Value, UiError> {
    let poll = controller.direct_command("jira", "poll_now", json!({})).await?;
    let feed = controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await?;
    runtime.connected.store(true, Ordering::Relaxed);
    update_presence_from_feed(&runtime, &feed);
    play_urgent_sound_if_enabled(&runtime, &feed);
    emit_surfaces(&app, "tray://feed", feed.clone());
    Ok(json!({ "poll": poll, "feed": feed }))
}

#[tauri::command]
pub async fn ui_tray_confluence_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: ConfluenceSaveInput,
) -> Result<Value, UiError> {
    if let Some(secret) = input.token.map(|s| s.trim().to_string()).filter(|s| !s.is_empty()) {
        controller
            .direct_credential_mutate_v2(
                "confluence",
                "confluence.token",
                MAX_SECRET_BYTES,
                credential_v2::Operation::Replace,
                &input.token_revision,
                Some(secret),
            )
            .await?;
    }

    controller
        .direct_command_with_revision(
            "confluence",
            "update_settings",
            json!({
                "base_url": input.base_url.trim(),
                "default_space": input.default_space.as_deref().unwrap_or("").trim(),
                "ca_file": input.ca_file.as_deref().unwrap_or("").trim(),
            }),
            &input.settings_revision,
        )
        .await?;

    let conn = controller.direct_query("confluence", "connection", json!({})).await?;
    let out = confluence_source_from(Ok(conn));
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "confluence" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_confluence_remove_token(
    app: AppHandle,
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_credential_mutate_v2(
            "confluence",
            "confluence.token",
            MAX_SECRET_BYTES,
            credential_v2::Operation::Remove,
            &token_revision,
            None,
        )
        .await?;
    let conn = controller.direct_query("confluence", "connection", json!({})).await?;
    let out = confluence_source_from(Ok(conn));
    emit_surfaces(&app, "tray://sources-changed", json!({ "source": "confluence" }));
    Ok(out)
}

#[tauri::command]
pub async fn ui_tray_confluence_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller
        .direct_query("confluence", "connection_check", json!({}))
        .await
}

#[tauri::command]
pub async fn ui_tray_voice_save(controller: State<'_, Controller>, input: VoiceSaveInput) -> Result<Value, UiError> {
    if let Some(secret) = input.stt_token.map(|s| s.trim().to_string()).filter(|s| !s.is_empty()) {
        controller
            .direct_credential_mutate_v2(
                "voice_bridge",
                "voice.stt_token",
                MAX_SECRET_BYTES,
                credential_v2::Operation::Replace,
                &input.token_revision,
                Some(secret),
            )
            .await?;
    }

    controller
        .direct_command_with_revision(
            "voice_bridge",
            "update_settings",
            json!({
                "stt_url": input.stt_url.trim(),
                "stt_model": input.stt_model.as_deref().unwrap_or("whisper-1").trim(),
                "stt_language": input.stt_language.as_deref().unwrap_or("ru").trim(),
                "tts_url": input.tts_url.as_deref().unwrap_or("").trim(),
                "tts_model": input.tts_model.as_deref().unwrap_or("tts-1").trim(),
                "tts_voice": input.tts_voice.as_deref().unwrap_or("alloy").trim(),
                "ws_enabled": input.ws_enabled,
                "port": input.port,
                "persona_name": input.persona_name.as_deref().unwrap_or("Серафима").trim(),
            }),
            &input.settings_revision,
        )
        .await?;

    let conn = controller.direct_query("voice_bridge", "connection", json!({})).await?;
    Ok(voice_source_from(Ok(conn)))
}

#[tauri::command]
pub async fn ui_tray_voice_remove_token(
    controller: State<'_, Controller>,
    token_revision: String,
) -> Result<Value, UiError> {
    controller
        .direct_credential_mutate_v2(
            "voice_bridge",
            "voice.stt_token",
            MAX_SECRET_BYTES,
            credential_v2::Operation::Remove,
            &token_revision,
            None,
        )
        .await?;
    let conn = controller.direct_query("voice_bridge", "connection", json!({})).await?;
    Ok(voice_source_from(Ok(conn)))
}

#[tauri::command]
pub async fn ui_tray_voice_check(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.direct_query("voice_bridge", "stt_check", json!({})).await
}

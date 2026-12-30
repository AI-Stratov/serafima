//! System tray runtime, menu, event bridges, and Tauri setup for personal Serafima.

mod commands;
mod connections;
mod hotkey;
mod icons;
mod memory;
#[cfg(target_os = "macos")]
mod native_widget;
mod prefs;
mod sources;
mod surface;
mod themes;
mod voice;
mod window;
mod work_sources;

#[cfg(test)]
mod tests;

use std::collections::{HashSet, VecDeque};
use std::path::PathBuf;
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;
use serde_json::{Value, json};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, WindowEvent};
use tauri_plugin_autostart::MacosLauncher;
use tauri_plugin_global_shortcut::ShortcutState;

use super::commands as text_commands;
use super::controller::Controller;
use super::transport::ConnectionEvent;

pub use commands::{
    ActionGateInput, SavePrefsInput, build_action_gate_request, ui_tray_action_gate, ui_tray_clear_diagnostics,
    ui_tray_diagnostics, ui_tray_feed, ui_tray_feedback, ui_tray_gitlab_react, ui_tray_hide, ui_tray_hide_settings,
    ui_tray_mutate, ui_tray_open_settings, ui_tray_open_url, ui_tray_record_diagnostic, ui_tray_rule_toggle,
    ui_tray_rule_upsert, ui_tray_rules_list, ui_tray_save_prefs, ui_tray_set_pinned, ui_tray_set_quiet,
    ui_tray_set_widget_visible, ui_tray_show_popover, ui_tray_source_comment, ui_tray_state,
};
pub use connections::{
    ConnectionRef, ConnectionsCatalog, ui_tray_connection_apply, ui_tray_connection_read, ui_tray_connections_list,
};
pub use hotkey::HotkeyState;
pub use icons::{ICON_SIZE, TrayPresence, presence_tooltip, render_tray_rgba};
pub use prefs::{
    TrayPrefs, default_hotkey, detect_new_urgent_ids, load_prefs, prefs_path, save_prefs, validate_external_url,
};
pub use sources::{
    ConfluenceSaveInput, JiraSaveInput, VoiceSaveInput, ui_tray_confluence_check, ui_tray_confluence_remove_token,
    ui_tray_confluence_save, ui_tray_gitlab_check, ui_tray_gitlab_remove, ui_tray_gitlab_save, ui_tray_gitlab_watch,
    ui_tray_jira_check, ui_tray_jira_poll, ui_tray_jira_remove_token, ui_tray_jira_save, ui_tray_sources_status,
    ui_tray_voice_check, ui_tray_voice_remove_token, ui_tray_voice_save,
};
pub use voice::{ui_tray_mic_cancel, ui_tray_mic_devices, ui_tray_mic_start, ui_tray_mic_stop_and_transcribe};
pub use window::{
    MonitorRect, TrayAnchor, clamp_popover_origin, hide_popover, hide_settings, hide_widget, rect_to_anchor,
    resolve_popover_anchor, select_monitor_index_for_point, should_hide_on_blur, should_ignore_click_after_blur,
    show_popover, show_settings, show_widget, toggle_popover,
};
pub use work_sources::{
    MailCalendarSaveInput, SentrySaveInput, TelegramAllowedChat, TelegramChatId, TelegramFullSaveInput,
    ui_tray_mail_calendar_check, ui_tray_mail_calendar_poll, ui_tray_mail_calendar_remove_secret,
    ui_tray_mail_calendar_save, ui_tray_sentry_check, ui_tray_sentry_poll, ui_tray_sentry_remove_token,
    ui_tray_sentry_save, ui_tray_telegram_check, ui_tray_telegram_full_save, ui_tray_telegram_poll,
    ui_tray_telegram_remove_session,
};

use hotkey::try_register_startup_hotkey;
use window::{POPOVER_LABEL, SETTINGS_LABEL, WIDGET_LABEL, set_widget_enabled};

const TRAY_ID: &str = "serafima-tray";
const MAX_DIAGNOSTIC_ENTRIES: usize = 40;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DiagnosticEntry {
    pub ts_ms: u64,
    pub source: String,
    pub code: String,
    pub detail: String,
}

pub struct TrayRuntime {
    pub(crate) data_dir: PathBuf,
    pub(crate) presence: Mutex<TrayPresence>,
    pub(crate) prefs: Mutex<TrayPrefs>,
    pub(crate) theme_access: Mutex<()>,
    pub(crate) hotkey: Mutex<HotkeyState>,
    pub(crate) tray_icon: Mutex<Option<TrayIcon>>,
    pub(crate) last_tray_anchor: Mutex<Option<TrayAnchor>>,
    pub(crate) seen_urgent_ids: Mutex<HashSet<String>>,
    pub(crate) diagnostics: Mutex<VecDeque<DiagnosticEntry>>,
    pub(crate) urgent_seeded: AtomicBool,
    pub(crate) widget_positioned: AtomicBool,
    #[cfg(target_os = "macos")]
    native_widget: native_widget::Publisher,
    pub(crate) settings_positioned: AtomicBool,
    surfaces: Mutex<surface::Surfaces>,
    pub(crate) mic_starting: AtomicBool,
    pub(crate) recorder: Mutex<crate::mic::Slot<crate::mic::Recorder>>,
    pub(crate) last_shown_ms: AtomicU64,
    pub(crate) last_hidden_ms: AtomicU64,
    pub(crate) settings_pinned: AtomicBool,
    pub(crate) mic_pinned: AtomicBool,
    pub(crate) connected: AtomicBool,
}

impl TrayRuntime {
    pub fn new(data_dir: PathBuf) -> Self {
        let prefs = load_prefs(&data_dir);
        let requested = prefs.hotkey.clone();
        Self {
            data_dir,
            presence: Mutex::new(TrayPresence::Offline),
            prefs: Mutex::new(prefs),
            theme_access: Mutex::new(()),
            hotkey: Mutex::new(HotkeyState {
                requested,
                active: None,
                conflict: None,
            }),
            tray_icon: Mutex::new(None),
            last_tray_anchor: Mutex::new(None),
            seen_urgent_ids: Mutex::new(HashSet::new()),
            diagnostics: Mutex::new(VecDeque::new()),
            urgent_seeded: AtomicBool::new(false),
            widget_positioned: AtomicBool::new(false),
            #[cfg(target_os = "macos")]
            native_widget: native_widget::Publisher::default(),
            settings_positioned: AtomicBool::new(false),
            surfaces: Mutex::default(),
            mic_starting: AtomicBool::new(false),
            recorder: Mutex::new(crate::mic::Slot::default()),
            last_shown_ms: AtomicU64::new(0),
            last_hidden_ms: AtomicU64::new(0),
            settings_pinned: AtomicBool::new(false),
            mic_pinned: AtomicBool::new(false),
            connected: AtomicBool::new(false),
        }
    }

    pub fn is_pinned(&self) -> bool {
        self.settings_pinned.load(Ordering::Relaxed) || self.mic_pinned.load(Ordering::Relaxed)
    }

    pub fn set_settings_pinned(&self, pinned: bool) {
        self.settings_pinned.store(pinned, Ordering::Relaxed);
    }

    pub fn set_mic_pinned(&self, pinned: bool) {
        self.mic_pinned.store(pinned, Ordering::Relaxed);
    }

    pub fn record_diagnostic(&self, source: &str, code: &str, detail: &str) {
        let clean_detail = detail.trim();
        if clean_detail.is_empty() && code.trim().is_empty() {
            return;
        }
        let mut bounded = clean_detail.chars().take(400).collect::<String>();
        if clean_detail.chars().count() > 400 {
            bounded.push_str("...");
        }
        let mut log = self.diagnostics.lock().unwrap();
        if log.len() >= MAX_DIAGNOSTIC_ENTRIES {
            log.pop_front();
        }
        log.push_back(DiagnosticEntry {
            ts_ms: now_millis(),
            source: source.trim().to_string(),
            code: code.trim().to_string(),
            detail: bounded,
        });
    }

    pub fn diagnostics_snapshot(&self) -> Vec<DiagnosticEntry> {
        self.diagnostics.lock().unwrap().iter().cloned().collect()
    }

    pub fn clear_diagnostics(&self) {
        self.diagnostics.lock().unwrap().clear();
    }

    pub fn set_presence(&self, presence: TrayPresence) {
        *self.presence.lock().unwrap() = presence;
        if let Some(icon) = self.tray_icon.lock().unwrap().as_ref() {
            let image = tauri::image::Image::new_owned(render_tray_rgba(presence), ICON_SIZE, ICON_SIZE);
            let _ = icon.set_icon_with_as_template(Some(image), cfg!(target_os = "macos"));
            let _ = icon.set_tooltip(Some(presence_tooltip(presence)));
        }
    }

    #[cfg(target_os = "macos")]
    fn publish_widget(&self, content: native_widget::Content) {
        if !self.native_widget.publish(content) {
            self.record_diagnostic("widget", "write_failed", "Не удалось обновить виджет рабочего стола.");
        }
    }
}

pub(crate) fn now_millis() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

fn debug_enabled() -> bool {
    std::env::var_os("SERAFIMA_TRAY_DEBUG").is_some_and(|v| v == "1")
}

pub(crate) fn debug_log(msg: &str) {
    if debug_enabled() {
        eprintln!("[serafima-tray] {msg}");
    }
}

pub(crate) fn app_version(app: &AppHandle) -> String {
    if let Some(v) = option_env!("SERAFIMA_APP_VERSION") {
        return v.to_string();
    }
    app.package_info().version.to_string()
}

pub(crate) fn emit_surfaces(app: &AppHandle, event: &str, payload: Value) {
    let _ = app.emit_to(POPOVER_LABEL, event, payload.clone());
    let _ = app.emit_to(WIDGET_LABEL, event, payload.clone());
    let _ = app.emit_to(SETTINGS_LABEL, event, payload);
}

pub(crate) fn play_urgent_sound_if_enabled(runtime: &TrayRuntime, feed: &Value) {
    let quiet_active = feed
        .get("quiet_until")
        .and_then(Value::as_str)
        .is_some_and(|s| !s.is_empty());
    let sound_enabled = runtime.prefs.lock().unwrap().sound_enabled;
    let seeded = runtime.urgent_seeded.swap(true, Ordering::Relaxed);
    let fresh = {
        let mut seen = runtime.seen_urgent_ids.lock().unwrap();
        detect_new_urgent_ids(&mut seen, seeded, feed, quiet_active)
    };
    if sound_enabled && !fresh.is_empty() {
        #[cfg(target_os = "macos")]
        {
            if let Ok(mut child) = std::process::Command::new("/usr/bin/afplay")
                .arg("/System/Library/Sounds/Pop.aiff")
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .spawn()
            {
                std::thread::spawn(move || {
                    let _ = child.wait();
                });
            }
        }
    }
}

pub(crate) fn update_presence_from_feed(runtime: &TrayRuntime, feed: &Value) {
    let state = feed.get("presence_state").and_then(Value::as_str).unwrap_or("idle");
    let next = match state {
        "degraded" => TrayPresence::Degraded,
        "attention" => TrayPresence::Attention,
        "working" | "thinking" => TrayPresence::Thinking,
        _ => TrayPresence::Idle,
    };
    runtime.set_presence(next);
}

pub fn run(controller: Controller, context: ::tauri::Context<::tauri::Wry>) -> Result<(), String> {
    let runtime = TrayRuntime::new(controller.data_dir().to_path_buf());
    let text_rx = controller.text_events();
    let conn_rx = controller.connection_events();
    ::tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _, event| {
                    debug_log(&format!("global_shortcut state={:?}", event.state));
                    if event.state == ShortcutState::Pressed {
                        toggle_popover(app, None);
                    }
                })
                .build(),
        )
        .manage(controller)
        .manage(runtime)
        .invoke_handler(::tauri::generate_handler![
            commands::ui_tray_state,
            surface::ui_tray_surface,
            commands::ui_tray_feed,
            commands::ui_tray_mutate,
            commands::ui_tray_feedback,
            commands::ui_tray_set_quiet,
            commands::ui_tray_rules_list,
            commands::ui_tray_rule_toggle,
            commands::ui_tray_rule_upsert,
            commands::ui_tray_save_prefs,
            commands::ui_tray_set_pinned,
            commands::ui_tray_show_popover,
            commands::ui_tray_open_settings,
            commands::ui_tray_hide_settings,
            commands::ui_tray_diagnostics,
            commands::ui_tray_record_diagnostic,
            commands::ui_tray_clear_diagnostics,
            commands::ui_tray_set_widget_visible,
            voice::ui_tray_mic_devices,
            voice::ui_tray_mic_start,
            voice::ui_tray_mic_cancel,
            voice::ui_tray_mic_stop_and_transcribe,
            commands::ui_tray_open_url,
            commands::ui_tray_hide,
            sources::ui_tray_sources_status,
            connections::ui_tray_connections_list,
            connections::ui_tray_connection_read,
            connections::ui_tray_connection_apply,
            sources::ui_tray_gitlab_save,
            sources::ui_tray_gitlab_remove,
            sources::ui_tray_gitlab_check,
            sources::ui_tray_gitlab_watch,
            sources::ui_tray_gitlab_confirm,
            sources::ui_tray_jira_save,
            sources::ui_tray_jira_remove_token,
            sources::ui_tray_jira_check,
            sources::ui_tray_jira_poll,
            sources::ui_tray_confluence_save,
            sources::ui_tray_confluence_remove_token,
            sources::ui_tray_confluence_check,
            sources::ui_tray_voice_save,
            sources::ui_tray_voice_remove_token,
            sources::ui_tray_voice_check,
            work_sources::ui_tray_sentry_save,
            work_sources::ui_tray_sentry_remove_token,
            work_sources::ui_tray_sentry_check,
            work_sources::ui_tray_sentry_poll,
            work_sources::ui_tray_mail_calendar_save,
            work_sources::ui_tray_mail_calendar_remove_secret,
            work_sources::ui_tray_mail_calendar_check,
            work_sources::ui_tray_mail_calendar_poll,
            work_sources::ui_tray_telegram_full_save,
            work_sources::ui_tray_telegram_remove_session,
            work_sources::ui_tray_telegram_check,
            work_sources::ui_tray_telegram_poll,
            commands::ui_tray_action_gate,
            commands::ui_tray_source_comment,
            commands::ui_tray_gitlab_react,
            themes::ui_tray_themes_list,
            themes::ui_tray_theme_import,
            themes::ui_tray_theme_delete,
            themes::ui_tray_open_themes_dir,
            memory::ui_tray_memory_available,
            memory::ui_tray_memory_list,
            memory::ui_tray_memory_get,
            memory::ui_tray_memory_apply,
            memory::ui_tray_memory_status,
            text_commands::ui_text_snapshot,
            text_commands::ui_text_directory_refresh,
            text_commands::ui_text_submit,
            text_commands::ui_text_cancel,
            text_commands::ui_text_read,
            text_commands::ui_text_retry,
            text_commands::ui_text_discard,
            text_commands::ui_text_subscribe,
        ])
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);

            let open_item = MenuItem::with_id(app, "open", "Открыть Серафиму", true, None::<&str>)?;
            let widget_item = MenuItem::with_id(app, "toggle_widget", "Плавающий мини-виджет", true, None::<&str>)?;
            let settings_item = MenuItem::with_id(app, "settings", "Настройки…", true, None::<&str>)?;
            let quiet_item = MenuItem::with_id(app, "quiet_hour", "Не беспокоить 1 час", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Выйти", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &open_item,
                    &widget_item,
                    &settings_item,
                    &quiet_item,
                    &PredefinedMenuItem::separator(app)?,
                    &quit_item,
                ],
            )?;

            let initial_image =
                tauri::image::Image::new_owned(render_tray_rgba(TrayPresence::Offline), ICON_SIZE, ICON_SIZE);
            let tray = TrayIconBuilder::with_id(TRAY_ID)
                .tooltip(presence_tooltip(TrayPresence::Offline))
                .icon(initial_image)
                .icon_as_template(cfg!(target_os = "macos"))
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_tray_icon_event(|tray, event| {
                    debug_log(&format!("tray_icon_event={event:?}"));
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        rect,
                        ..
                    } = event
                    {
                        let anchor = rect_to_anchor(&rect);
                        if let Some(found) = anchor {
                            *tray
                                .app_handle()
                                .state::<TrayRuntime>()
                                .last_tray_anchor
                                .lock()
                                .unwrap() = Some(found);
                        }
                        let state = tray.app_handle().state::<TrayRuntime>();
                        if should_ignore_click_after_blur(now_millis(), state.last_hidden_ms.load(Ordering::Relaxed)) {
                            debug_log("tray_icon_event ignored click right after blur hide");
                            return;
                        }
                        toggle_popover(tray.app_handle(), anchor);
                    }
                })
                .on_menu_event(|app, event| {
                    debug_log(&format!("menu_event id={}", event.id().as_ref()));
                    match event.id().as_ref() {
                        "open" => show_popover(app, None),
                        "toggle_widget" => {
                            let rt = app.state::<TrayRuntime>();
                            let next = !rt.prefs.lock().unwrap().widget_enabled;
                            let _ = set_widget_enabled(app, &rt, next);
                        }
                        "settings" => {
                            hide_popover(app);
                            show_settings(app, Some("general"));
                        }
                        "quiet_hour" => {
                            let _ = app.emit_to(POPOVER_LABEL, "tray://quiet-hour", json!({ "minutes": 60 }));
                            show_popover(app, None);
                        }
                        "quit" => app.exit(0),
                        _ => {}
                    }
                })
                .build(app)?;

            *app.state::<TrayRuntime>().tray_icon.lock().unwrap() = Some(tray);
            try_register_startup_hotkey(app.handle(), &app.state::<TrayRuntime>());
            debug_log(&format!(
                "setup popover_present={} settings_present={} hotkey={:?}",
                app.get_webview_window(POPOVER_LABEL).is_some(),
                app.get_webview_window(SETTINGS_LABEL).is_some(),
                *app.state::<TrayRuntime>().hotkey.lock().unwrap()
            ));

            let initial_prefs = app.state::<TrayRuntime>().prefs.lock().unwrap().clone();
            #[cfg(target_os = "macos")]
            themes::sync_widget_appearance(
                &initial_prefs,
                &themes::build_theme_catalog(&app.state::<TrayRuntime>().data_dir),
            );

            if let Some(window) = app.get_webview_window(POPOVER_LABEL) {
                let _ = window.set_visible_on_all_workspaces(true);
                window::apply_window_surface_effects(&window, &initial_prefs);
                let handle = app.handle().clone();
                window.on_window_event(move |event| match event {
                    WindowEvent::CloseRequested { api, .. } => {
                        api.prevent_close();
                        hide_popover(&handle);
                    }
                    WindowEvent::Focused(focused) => {
                        let state = handle.state::<TrayRuntime>();
                        let last = state.last_shown_ms.load(Ordering::Relaxed);
                        let pinned = state.is_pinned();
                        let elapsed = now_millis().saturating_sub(last);
                        let hide = !*focused && should_hide_on_blur(now_millis(), last, pinned);
                        debug_log(&format!(
                            "window_event focused={focused} elapsed_ms={elapsed} pinned={pinned} hide={hide}"
                        ));
                        if hide {
                            state.last_hidden_ms.store(now_millis(), Ordering::Relaxed);
                            hide_popover(&handle);
                        }
                    }
                    _ => {}
                });
            }

            if let Some(settings_win) = app.get_webview_window(SETTINGS_LABEL) {
                window::apply_window_surface_effects(&settings_win, &initial_prefs);
                let handle = app.handle().clone();
                settings_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        hide_settings(&handle);
                    }
                });
            }

            if let Some(widget_win) = app.get_webview_window(WIDGET_LABEL) {
                let _ = widget_win.set_visible_on_all_workspaces(true);
                window::apply_window_surface_effects(&widget_win, &initial_prefs);
                let handle = app.handle().clone();
                widget_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let rt = handle.state::<TrayRuntime>();
                        let _ = set_widget_enabled(&handle, &rt, false);
                    }
                });
            }

            if app.state::<TrayRuntime>().prefs.lock().unwrap().widget_enabled {
                show_widget(app.handle());
            }

            if std::env::var_os("SERAFIMA_TRAY_SHOW_ON_START").is_some_and(|v| v == "1") {
                show_popover(app.handle(), None);
            }

            themes::watch_omarchy(app.handle().clone());
            spawn_event_bridges(app.handle().clone(), text_rx, conn_rx);
            Ok(())
        })
        .build(context)
        .map_err(|e| format!("serafima-tray не запустилась: {e}"))?
        .run(handle_app_event);
    Ok(())
}

#[cfg(target_os = "macos")]
fn handle_app_event(app: &AppHandle, event: tauri::RunEvent) {
    match event {
        tauri::RunEvent::Opened { urls } if urls.iter().any(native_widget::opens_inbox) => show_popover(app, None),
        tauri::RunEvent::Exit => app
            .state::<TrayRuntime>()
            .publish_widget(native_widget::Content::offline()),
        _ => {}
    }
}

#[cfg(not(target_os = "macos"))]
fn handle_app_event(_: &AppHandle, _: tauri::RunEvent) {}

fn publish_connected_feed(app: &AppHandle, feed: Value) {
    let runtime = app.state::<TrayRuntime>();
    runtime.connected.store(true, Ordering::Relaxed);
    update_presence_from_feed(&runtime, &feed);
    play_urgent_sound_if_enabled(&runtime, &feed);
    #[cfg(target_os = "macos")]
    if let Some(content) = native_widget::Content::from_feed(&feed) {
        runtime.publish_widget(content);
    }
    emit_surfaces(app, "tray://feed", feed);
}

async fn sync_connected_feed(app: &AppHandle) {
    let runtime = app.state::<TrayRuntime>();
    let controller = app.state::<Controller>();
    match controller
        .direct_query("suggestions", "feed", json!({ "limit": 10 }))
        .await
    {
        Ok(feed) => {
            publish_connected_feed(app, feed);
            emit_surfaces(app, "tray://connection", json!({ "connected": true }));
        }
        Err(err) => {
            debug_log(&format!("sync_connected_feed err={}: {}", err.code, err.message));
            runtime.record_diagnostic("feed", &err.code, &err.message);
            if runtime.connected.load(Ordering::Relaxed) {
                emit_surfaces(app, "tray://connection", json!({ "connected": true }));
            }
        }
    }
}

fn spawn_event_bridges(
    app: AppHandle,
    mut text_rx: tokio::sync::broadcast::Receiver<Value>,
    mut conn_rx: tokio::sync::broadcast::Receiver<ConnectionEvent>,
) {
    let text_app = app.clone();
    tauri::async_runtime::spawn(async move {
        loop {
            match text_rx.recv().await {
                Ok(event) => {
                    let _ = text_app.emit_to(POPOVER_LABEL, "ui://text-event", event);
                }
                Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => continue,
                Err(tokio::sync::broadcast::error::RecvError::Closed) => break,
            }
        }
    });

    tauri::async_runtime::spawn(async move {
        if app
            .state::<Controller>()
            .subscribe_events(&["suggestions.feed", "text.stream"])
            .await
            .is_ok()
        {
            sync_connected_feed(&app).await;
        } else {
            #[cfg(target_os = "macos")]
            app.state::<TrayRuntime>()
                .publish_widget(native_widget::Content::offline());
        }
        let mut refresh = tokio::time::interval(std::time::Duration::from_secs(30));
        refresh.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        refresh.tick().await;
        loop {
            tokio::select! {
                ev = conn_rx.recv() => {
                    match ev {
                        Ok(ConnectionEvent::Ready { .. }) => {
                            app.state::<TrayRuntime>().connected.store(true, Ordering::Relaxed);
                            let _ = app
                                .state::<Controller>()
                                .subscribe_events(&["suggestions.feed", "text.stream"])
                                .await;
                            sync_connected_feed(&app).await;
                        }
                        Ok(ConnectionEvent::ServerEvent { topic, payload }) if topic == "suggestions.feed" => {
                            publish_connected_feed(&app, payload);
                        }
                        Ok(ConnectionEvent::ServerEvent { topic, payload }) if topic == "text.stream" => {
                            let _ = app.emit_to(POPOVER_LABEL, "tray://text-stream", payload);
                        }
                        Ok(ConnectionEvent::ServerEvent { .. }) => {}
                        Ok(ConnectionEvent::Disconnected) => {
                            let runtime = app.state::<TrayRuntime>();
                            runtime.connected.store(false, Ordering::Relaxed);
                            runtime.set_presence(TrayPresence::Offline);
                            #[cfg(target_os = "macos")]
                            runtime.publish_widget(native_widget::Content::offline());
                            emit_surfaces(&app, "tray://connection", json!({ "connected": false }));
                        }
                        Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => {
                            let _ = app
                                .state::<Controller>()
                                .subscribe_events(&["suggestions.feed", "text.stream"])
                                .await;
                            sync_connected_feed(&app).await;
                        }
                        Err(tokio::sync::broadcast::error::RecvError::Closed) => break,
                    }
                }
                _ = refresh.tick() => {
                    if app.state::<TrayRuntime>().connected.load(Ordering::Relaxed) {
                        sync_connected_feed(&app).await;
                    }
                }
            }
        }
    });
}

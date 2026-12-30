//! Popover, settings, and mini-widget window positioning, activation, and blur guards.

use std::sync::atomic::Ordering;

use serde_json::json;
#[cfg(any(target_os = "macos", target_os = "windows"))]
use tauri::window::{Effect, EffectState, EffectsBuilder};
use tauri::{AppHandle, Emitter, LogicalPosition, LogicalSize, Manager, Monitor, WebviewWindow};

use super::prefs::{TrayPrefs, WidgetSize, save_prefs};
use super::surface;
use super::{TrayRuntime, debug_log, emit_surfaces, now_millis};
use crate::ui::UiError;

pub(crate) const POPOVER_LABEL: &str = "popover";
pub(crate) const WIDGET_LABEL: &str = "widget";
pub(crate) const SETTINGS_LABEL: &str = "settings";
const POPOVER_WIDTH: i32 = 404;
const POPOVER_HEIGHT: i32 = 540;
const SETTINGS_WIDTH: i32 = 520;
const SETTINGS_HEIGHT: i32 = 640;
const BLUR_GUARD_MS: u64 = 280;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TrayAnchor {
    Physical(i32, i32),
    Logical(i32, i32),
}

pub fn should_hide_on_blur(now_ms: u64, last_shown_ms: u64, pinned: bool) -> bool {
    !pinned && now_ms.saturating_sub(last_shown_ms) >= BLUR_GUARD_MS
}

pub fn should_ignore_click_after_blur(now_ms: u64, last_hidden_ms: u64) -> bool {
    last_hidden_ms > 0 && now_ms.saturating_sub(last_hidden_ms) < 250
}

pub fn resolve_popover_anchor(
    explicit_anchor: Option<TrayAnchor>,
    last_tray_anchor: Option<TrayAnchor>,
) -> Option<TrayAnchor> {
    explicit_anchor.or(last_tray_anchor)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MonitorRect {
    pub origin: (i32, i32),
    pub size: (i32, i32),
}

pub fn select_monitor_index_for_point(monitors: &[MonitorRect], point: (i32, i32)) -> Option<usize> {
    let (px, py) = point;
    monitors.iter().position(|rect| {
        let (mx, my) = rect.origin;
        let (mw, mh) = rect.size;
        mw > 0 && mh > 0 && px >= mx && px < mx + mw && py >= my && py < my + mh
    })
}

pub fn rect_to_anchor(rect: &tauri::Rect) -> Option<TrayAnchor> {
    match (rect.position, rect.size) {
        (tauri::Position::Physical(pos), tauri::Size::Physical(size)) => {
            if size.width == 0 || size.height == 0 {
                return None;
            }
            Some(TrayAnchor::Physical(
                pos.x + (size.width as i32) / 2,
                pos.y + (size.height as i32) * 3 / 4,
            ))
        }
        (tauri::Position::Logical(pos), tauri::Size::Logical(size)) => {
            if size.width <= 0.0 || size.height <= 0.0 {
                return None;
            }
            Some(TrayAnchor::Logical(
                (pos.x + size.width * 0.5).round() as i32,
                (pos.y + size.height * 0.75).round() as i32,
            ))
        }
        _ => None,
    }
}

pub fn clamp_popover_origin(
    anchor: Option<(i32, i32)>,
    monitor_origin: (i32, i32),
    monitor_size: (i32, i32),
    popover_size: (i32, i32),
) -> (i32, i32) {
    let margin = 12;
    let (mx, my) = monitor_origin;
    let (mw, mh) = monitor_size;
    let (pw, ph) = popover_size;
    let min_x = mx + margin;
    let max_x = (mx + mw - pw - margin).max(min_x);
    let min_y = my + margin;
    let max_y = (my + mh - ph - margin).max(min_y);
    let (raw_x, raw_y) = match anchor {
        Some((ax, ay)) => {
            let x = ax - pw / 2;
            let y = if ay < my + mh / 2 { ay + 12 } else { ay - ph - 12 };
            (x, y)
        }
        None => (mx + (mw - pw) / 2, my + (mh / 6).max(48)),
    };
    (raw_x.clamp(min_x, max_x), raw_y.clamp(min_y, max_y))
}

#[cfg(target_os = "macos")]
fn activate_macos_window(window: &WebviewWindow, floating_status_level: bool) {
    if let Some(mtm) = objc2::MainThreadMarker::new() {
        let app = objc2_app_kit::NSApplication::sharedApplication(mtm);
        app.activate();
        #[allow(deprecated)]
        app.activateIgnoringOtherApps(true);

        let running = objc2_app_kit::NSRunningApplication::currentApplication();
        #[allow(deprecated)]
        let opts = objc2_app_kit::NSApplicationActivationOptions::ActivateAllWindows
            | objc2_app_kit::NSApplicationActivationOptions::ActivateIgnoringOtherApps;
        running.activateWithOptions(opts);

        if let Ok(ptr) = window.ns_window()
            && let Some(nn) = std::ptr::NonNull::new(ptr.cast::<objc2_app_kit::NSWindow>())
        {
            // SAFETY: executed on macOS main thread (`mtm`) for a live Tauri NSWindow.
            let ns_win = unsafe { nn.as_ref() };
            if floating_status_level {
                let behavior = ns_win.collectionBehavior()
                    | objc2_app_kit::NSWindowCollectionBehavior::CanJoinAllSpaces
                    | objc2_app_kit::NSWindowCollectionBehavior::FullScreenAuxiliary;
                ns_win.setCollectionBehavior(behavior);
                ns_win.setLevel(objc2_app_kit::NSStatusWindowLevel);
                ns_win.orderFrontRegardless();
            }
            ns_win.makeKeyAndOrderFront(None);
        }
    }
}

#[cfg(not(target_os = "macos"))]
fn activate_macos_window(_window: &WebviewWindow, _floating_status_level: bool) {}

fn find_active_monitor(window: &WebviewWindow, app: &AppHandle) -> Option<Monitor> {
    if let Ok(cursor) = app.cursor_position() {
        if let Ok(Some(mon)) = app.monitor_from_point(cursor.x, cursor.y) {
            return Some(mon);
        }
        if let Ok(monitors) = app.available_monitors() {
            let rects: Vec<MonitorRect> = monitors
                .iter()
                .map(|m| {
                    let p = m.position();
                    let s = m.size();
                    MonitorRect {
                        origin: (p.x, p.y),
                        size: (s.width as i32, s.height as i32),
                    }
                })
                .collect();
            if let Some(idx) =
                select_monitor_index_for_point(&rects, (cursor.x.round() as i32, cursor.y.round() as i32))
            {
                return monitors.into_iter().nth(idx);
            }
        }
    }
    window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| app.primary_monitor().ok().flatten())
}

fn position_popover(window: &WebviewWindow, app: &AppHandle, anchor: Option<TrayAnchor>) {
    let anchor_monitor = anchor.and_then(|anc| {
        app.available_monitors().ok().and_then(|monitors| {
            monitors.into_iter().find(|m| {
                let scale = m.scale_factor().max(1.0);
                let p = m.position();
                let s = m.size();
                match anc {
                    TrayAnchor::Physical(ax, ay) => {
                        ax >= p.x && ax < p.x + s.width as i32 && ay >= p.y && ay < p.y + s.height as i32
                    }
                    TrayAnchor::Logical(lx, ly) => {
                        let mx = (p.x as f64 / scale).round() as i32;
                        let my = (p.y as f64 / scale).round() as i32;
                        let mw = (s.width as f64 / scale).round() as i32;
                        let mh = (s.height as f64 / scale).round() as i32;
                        lx >= mx && lx < mx + mw && ly >= my && ly < my + mh
                    }
                }
            })
        })
    });
    let monitor = anchor_monitor.or_else(|| find_active_monitor(window, app));
    if let Some(m) = monitor {
        let scale = m.scale_factor().max(1.0);
        let area = m.work_area();
        let logical_anchor = anchor.map(|anc| match anc {
            TrayAnchor::Physical(ax, ay) => ((ax as f64 / scale).round() as i32, (ay as f64 / scale).round() as i32),
            TrayAnchor::Logical(lx, ly) => (lx, ly),
        });
        let (x, y) = clamp_popover_origin(
            logical_anchor,
            (
                (area.position.x as f64 / scale).round() as i32,
                (area.position.y as f64 / scale).round() as i32,
            ),
            (
                (area.size.width as f64 / scale).round() as i32,
                (area.size.height as f64 / scale).round() as i32,
            ),
            (POPOVER_WIDTH, POPOVER_HEIGHT),
        );
        let set_res = window.set_position(LogicalPosition::new(x as f64, y as f64));
        debug_log(&format!(
            "position_popover scale={scale} anchor={logical_anchor:?} area=({},{},{}x{}) target=({x},{y}) set_res={set_res:?}",
            area.position.x, area.position.y, area.size.width, area.size.height
        ));
    } else {
        debug_log("position_popover monitor=None");
    }
}

enum PopoverAction {
    Show,
    ShowCard(String),
    Hide,
    Toggle,
}

fn update_popover(app: &AppHandle, action: PopoverAction, anchor: Option<TrayAnchor>) {
    let handle = app.clone();
    let dispatch = app.run_on_main_thread(move || {
        let Some(window) = handle.get_webview_window(POPOVER_LABEL) else {
            return;
        };
        let runtime = handle.state::<TrayRuntime>();
        let show = match &action {
            PopoverAction::Toggle => match window.is_visible() {
                Ok(visible) => !visible,
                Err(err) => {
                    debug_log(&format!("popover visibility: {err}"));
                    return;
                }
            },
            PopoverAction::Show | PopoverAction::ShowCard(_) => true,
            PopoverAction::Hide => false,
        };
        if !show {
            if window.hide().is_ok() {
                surface::set_visible(&handle, &runtime, POPOVER_LABEL, false);
                super::voice::cancel_recording(&handle, &runtime, None);
            }
            return;
        }
        let cached = *runtime.last_tray_anchor.lock().unwrap();
        let anchor = resolve_popover_anchor(anchor, cached);
        runtime.last_shown_ms.store(now_millis(), Ordering::Relaxed);
        let _ = window.set_visible_on_all_workspaces(true);
        position_popover(&window, &handle, anchor);
        activate_macos_window(&window, true);
        if let Err(err) = window.show() {
            debug_log(&format!("popover show: {err}"));
            return;
        }
        let _ = window.set_focus();
        activate_macos_window(&window, true);
        runtime.last_shown_ms.store(now_millis(), Ordering::Relaxed);
        surface::set_visible(&handle, &runtime, POPOVER_LABEL, true);
        let _ = handle.emit_to(POPOVER_LABEL, "tray://opened", json!({ "ts": now_millis() }));
        if let PopoverAction::ShowCard(id) = action {
            let _ = handle.emit_to(POPOVER_LABEL, "tray://focus-card", id);
        }
    });
    if let Err(err) = dispatch {
        debug_log(&format!("popover dispatch: {err}"));
    }
}

pub fn show_popover(app: &AppHandle, anchor: Option<TrayAnchor>) {
    update_popover(app, PopoverAction::Show, anchor);
}

pub(crate) fn show_card_in_popover(app: &AppHandle, id: String) {
    update_popover(app, PopoverAction::ShowCard(id), None);
}

pub fn hide_popover(app: &AppHandle) {
    update_popover(app, PopoverAction::Hide, None);
}

pub fn toggle_popover(app: &AppHandle, anchor: Option<TrayAnchor>) {
    update_popover(app, PopoverAction::Toggle, anchor);
}

fn position_settings_default(window: &WebviewWindow, app: &AppHandle) {
    if let Some(monitor) = find_active_monitor(window, app) {
        let scale = monitor.scale_factor().max(1.0);
        let area = monitor.work_area();
        let mx = (area.position.x as f64 / scale).round() as i32;
        let my = (area.position.y as f64 / scale).round() as i32;
        let mw = (area.size.width as f64 / scale).round() as i32;
        let mh = (area.size.height as f64 / scale).round() as i32;
        let x = mx + ((mw - SETTINGS_WIDTH) / 2).max(12);
        let y = my + ((mh - SETTINGS_HEIGHT) / 2).max(12);
        let _ = window.set_position(LogicalPosition::new(x as f64, y as f64));
    }
}

pub fn show_settings(app: &AppHandle, tab: Option<&str>) {
    let tab = tab.unwrap_or("general").to_owned();
    let handle = app.clone();
    let dispatch = app.run_on_main_thread(move || {
        let Some(window) = handle.get_webview_window(SETTINGS_LABEL) else {
            debug_log("show_settings missing settings window");
            return;
        };
        let rt = handle.state::<TrayRuntime>();
        if !rt.settings_positioned.swap(true, Ordering::Relaxed) {
            position_settings_default(&window, &handle);
        }
        let _ = window.unminimize();
        let _ = window.show();
        activate_macos_window(&window, false);
        let _ = window.set_focus();
        let _ = handle.emit_to(SETTINGS_LABEL, "tray://settings-tab", json!({ "tab": tab }));
    });
    if let Err(err) = dispatch {
        debug_log(&format!("show_settings run_on_main_thread err={err:?}"));
    }
}

pub fn hide_settings(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(window) = handle.get_webview_window(SETTINGS_LABEL) {
            let _ = window.hide();
        }
    });
}

fn place_widget(window: &WebviewWindow, app: &AppHandle, format: WidgetSize, first_show: bool) {
    let (width, height) = format.dimensions();
    let monitor = if first_show {
        find_active_monitor(window, app)
    } else {
        window
            .current_monitor()
            .ok()
            .flatten()
            .or_else(|| app.primary_monitor().ok().flatten())
    };
    let previous = (!first_show).then(|| window.outer_position().ok()).flatten();
    let _ = window.set_size(LogicalSize::new(width, height));
    let Some(monitor) = monitor else { return };
    let scale = monitor.scale_factor();
    let work = monitor.work_area();
    let start = work.position.to_logical::<f64>(scale);
    let area = work.size.to_logical::<f64>(scale);
    let origin = previous.map(|pos| pos.to_logical::<f64>(scale)).unwrap_or_else(|| {
        let screen = monitor.position().to_logical::<f64>(scale);
        let size = monitor.size().to_logical::<f64>(scale);
        LogicalPosition::new(
            screen.x + (size.width * 0.033).clamp(20.0, 56.0),
            screen.y + (size.height * 0.09).clamp(64.0, 100.0),
        )
    });
    let x = origin
        .x
        .clamp(start.x, start.x + (area.width - f64::from(width)).max(0.0));
    let y = origin
        .y
        .clamp(start.y, start.y + (area.height - f64::from(height)).max(0.0));
    let _ = window.set_position(LogicalPosition::new(x, y));
}

pub fn show_widget(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        let Some(window) = handle.get_webview_window(WIDGET_LABEL) else {
            return;
        };
        let _ = window.set_visible_on_all_workspaces(true);
        let runtime = handle.state::<TrayRuntime>();
        let format = runtime.prefs.lock().unwrap().widget_size;
        let first_show = !runtime.widget_positioned.swap(true, Ordering::Relaxed);
        place_widget(&window, &handle, format, first_show);
        if window.show().is_ok() {
            surface::set_visible(&handle, &runtime, WIDGET_LABEL, true);
        }
    });
}

pub fn hide_widget(app: &AppHandle) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Some(window) = handle.get_webview_window(WIDGET_LABEL)
            && window.hide().is_ok()
        {
            surface::set_visible(&handle, &handle.state::<TrayRuntime>(), WIDGET_LABEL, false);
        }
    });
}

pub(crate) fn set_widget_enabled(app: &AppHandle, runtime: &TrayRuntime, enabled: bool) -> Result<TrayPrefs, UiError> {
    let updated = {
        let mut prefs = runtime.prefs.lock().unwrap();
        prefs.widget_enabled = enabled;
        save_prefs(&runtime.data_dir, &prefs)?;
        prefs.clone()
    };
    if enabled {
        show_widget(app);
    } else {
        hide_widget(app);
    }
    emit_surfaces(app, "tray://prefs", json!(updated));
    Ok(updated)
}

fn resolved_surface_name(surface: &str) -> &str {
    match surface.trim() {
        "macos" | "windows" | "linux" | "omarchy" => surface.trim(),
        _ => super::themes::host_os_name(),
    }
}

pub(crate) fn apply_window_surface_effects(window: &WebviewWindow, prefs: &TrayPrefs) {
    let target = resolved_surface_name(&prefs.theme_surface);
    #[cfg(target_os = "macos")]
    {
        use super::prefs::PanelMaterial;
        if window.label() == POPOVER_LABEL {
            let _ = window.set_theme(match prefs.theme.as_str() {
                "light" => Some(tauri::Theme::Light),
                "dark" => Some(tauri::Theme::Dark),
                _ => None,
            });
        }
        if target == "macos" {
            let glass = prefs.theme_material == PanelMaterial::Glass;
            let radius = match (window.label(), glass) {
                (WIDGET_LABEL, _) => prefs.widget_size.radius(prefs.theme_material),
                (SETTINGS_LABEL, true) => 23.0,
                (_, true) => 24.0,
                (_, false) => 18.0,
            };
            let effects = EffectsBuilder::new()
                .effect(if glass { Effect::Popover } else { Effect::HudWindow })
                .state(EffectState::Active)
                .radius(radius)
                .build();
            let _ = window.set_effects(Some(effects));
            return;
        }
    }
    #[cfg(target_os = "windows")]
    {
        if target == "windows" {
            let effects = EffectsBuilder::new()
                .effect(Effect::Acrylic)
                .state(EffectState::Active)
                .build();
            let _ = window.set_effects(Some(effects));
            return;
        }
    }
    let _ = target;
    let _ = window.set_effects(None::<tauri::utils::config::WindowEffectsConfig>);
}

pub(crate) fn apply_surface_effects_for_app(app: &AppHandle, prefs: &TrayPrefs) {
    let prefs = prefs.clone();
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        for label in [POPOVER_LABEL, WIDGET_LABEL, SETTINGS_LABEL] {
            if let Some(window) = handle.get_webview_window(label) {
                apply_window_surface_effects(&window, &prefs);
            }
        }
    });
}

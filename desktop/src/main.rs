#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Arc;

use serde::Serialize;
use serde_json::Value;
use tauri::menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Emitter, Listener, LogicalPosition, LogicalSize, Manager, State, WebviewWindow, WindowEvent};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
use tauri_plugin_window_state::StateFlags;

use serafima_desktop::mic;
use serafima_desktop::ui;

mod hub;
mod settings;
#[cfg(test)]
mod words;

use hub::{Hub, Numbered, Snapshot};
use settings::Settings;

const MARGIN: f64 = 24.0;
const HIT_EVERY: std::time::Duration = std::time::Duration::from_millis(50);

#[derive(Default)]
struct Hits(std::sync::Mutex<Vec<[f64; 4]>>);

#[tauri::command]
fn hit_areas(hits: State<'_, Hits>, rects: Vec<[f64; 4]>) {
    *hits.0.lock().expect("замок зон аватара не отравлен") = rects;
}

fn pass_clicks_around(window: tauri::WebviewWindow) {
    std::thread::spawn(move || {
        let mut passing = None;
        while window.app_handle().get_webview_window(window.label()).is_some() {
            std::thread::sleep(HIT_EVERY);
            let (Ok(cursor), Ok(origin), Ok(scale), Ok(Some(primary))) = (
                window.cursor_position(),
                window.outer_position(),
                window.scale_factor(),
                window.primary_monitor(),
            ) else {
                continue;
            };
            let main = primary.scale_factor();
            let (x, y) = (
                cursor.x / main - f64::from(origin.x) / scale,
                cursor.y / main - f64::from(origin.y) / scale,
            );
            let over = window
                .state::<Hits>()
                .0
                .lock()
                .expect("замок зон аватара не отравлен")
                .iter()
                .any(|[left, top, w, h]| x >= *left && x <= left + w && y >= *top && y <= top + h);
            if passing != Some(!over) && window.set_ignore_cursor_events(!over).is_ok() {
                passing = Some(!over);
            }
        }
    });
}

#[tauri::command]
async fn attach(hub: State<'_, Arc<Hub>>) -> Result<Snapshot, ()> {
    Ok(hub.snapshot().await)
}

#[tauri::command]
async fn send(window: WebviewWindow, hub: State<'_, Arc<Hub>>, msg: Value) -> Result<bool, ()> {
    Ok(hub.send(window.label(), &msg).await)
}

impl<R: tauri::Runtime> hub::Windows for AppHandle<R> {
    fn server(&self, to: Option<&str>, ev: &Numbered) {
        route(self, to, ev);
    }

    fn down(&self, why: &str) {
        let _ = self.emit("down", why);
    }

    fn setup(&self, on: bool) {
        let _ = self.emit("setup", on);
    }
}

fn route<R: tauri::Runtime>(app: &AppHandle<R>, to: Option<&str>, ev: &Numbered) {
    let _ = match to {
        Some(label) => app.emit_to(label, "server", ev),
        None => app.emit("server", ev),
    };
}

#[derive(Default)]
struct Recording(std::sync::Mutex<mic::Slot<mic::Recorder>>);

#[tauri::command]
fn mic_devices() -> Vec<String> {
    mic::devices()
}

#[tauri::command]
fn mic_settings(app: AppHandle) -> Result<settings::Mic, String> {
    Ok(Settings::load(&config_dir(&app)?).mic)
}

#[tauri::command]
fn set_mic(app: AppHandle, mic: settings::Mic) -> Result<(), String> {
    mic.check()?;
    let shown = mic.clone();
    Settings::update(&config_dir(&app)?, |s| s.mic = mic)?;
    let _ = app.emit("mic-settings", shown);
    Ok(())
}

#[tauri::command]
fn mic_start(app: AppHandle, recording: State<'_, Recording>) -> Result<bool, String> {
    let settings = Settings::load(&config_dir(&app)?);
    let mut slot = recording.0.lock().expect("замок записи не отравлен");
    if slot.busy() {
        return Ok(!settings.mic_granted);
    }
    let mark = slot.mark();
    let (to, end) = (app.clone(), app.clone());
    let recorder = mic::Recorder::start(
        settings.mic.device.as_deref(),
        move |level| {
            let _ = to.emit_to("panel", "mic-level", level);
        },
        move || {
            let own = end
                .state::<Recording>()
                .0
                .lock()
                .expect("замок записи не отравлен")
                .take_own(mark);
            if own.is_some() {
                let _ = end.emit_to("panel", "mic-ended", ());
            }
        },
    )?;
    slot.put(mark, recorder);
    Ok(!settings.mic_granted)
}

#[tauri::command]
async fn mic_stop(app: AppHandle, hub: State<'_, Arc<Hub>>, recording: State<'_, Recording>) -> Result<bool, String> {
    let Some(recorder) = recording.0.lock().expect("замок записи не отравлен").take() else {
        return Ok(false);
    };
    let take = tauri::async_runtime::spawn_blocking(move || recorder.finish())
        .await
        .map_err(|e| e.to_string())?
        .ok_or("Запись оборвалась.")?;
    if take.too_short() {
        return Ok(false);
    }
    if take.muted() {
        return Err("Микрофон молчит: разреши Серафиме микрофон в Системных настройках, раздел «Конфиденциальность и безопасность».".into());
    }
    if let Err(e) = Settings::update(&config_dir(&app)?, |s| s.mic_granted = true) {
        eprintln!("отметка о разрешении микрофона не сохранилась: {e}");
    }
    use base64::Engine;
    let language = Settings::load(&config_dir(&app)?).mic.language;
    let msg = serde_json::json!({
        "type": "speech",
        "data": base64::engine::general_purpose::STANDARD.encode(take.wav()),
        "language": language,
    });
    if !hub.send("panel", &msg).await {
        return Err("Нет связи с сервером, запись не ушла.".into());
    }
    Ok(true)
}

#[tauri::command]
fn mic_cancel(recording: State<'_, Recording>) {
    if let Some(r) = recording.0.lock().expect("замок записи не отравлен").take() {
        std::thread::spawn(move || r.finish());
    }
}

const WINDOWS: [&str; 2] = ["panel", "cabinet"];

fn reachable(window: (i32, i32, u32), screens: &[(i32, i32, u32, u32)]) -> bool {
    const GRIP: i32 = 40;
    let (x, y, width) = window;
    screens.iter().any(|&(sx, sy, sw, sh)| {
        let (right, bottom) = (sx + sw as i32, sy + sh as i32);
        let overlap = (x + width as i32).min(right) - x.max(sx);
        y >= sy && y + GRIP <= bottom && overlap >= 2 * GRIP
    })
}

fn sizes(label: &str) -> Option<((f64, f64), (f64, f64))> {
    match label {
        "cabinet" => Some(((720.0, 520.0), (880.0, 680.0))),
        "panel" => Some(((320.0, 400.0), (420.0, 640.0))),
        _ => None,
    }
}

fn show(app: &AppHandle, label: &str) -> Result<(), String> {
    let window = app
        .get_webview_window(label)
        .ok_or_else(|| format!("окно {label} не описано в tauri.conf.json"))?;
    if let (Ok(at), Ok(size), Ok(monitors)) = (
        window.outer_position(),
        window.outer_size(),
        window.available_monitors(),
    ) {
        let screens: Vec<_> = monitors
            .iter()
            .map(|m| (m.position().x, m.position().y, m.size().width, m.size().height))
            .collect();
        if !screens.is_empty() && !reachable((at.x, at.y, size.width), &screens) {
            let _ = window.center();
        }
    }
    if let (Some((min, normal)), Ok(size), Ok(scale)) = (sizes(label), window.inner_size(), window.scale_factor()) {
        let size = size.to_logical::<f64>(scale);
        if size.width < min.0 || size.height < min.1 {
            let _ = window.set_size(tauri::LogicalSize::new(normal.0, normal.1));
            let _ = window.center();
        }
    }
    window.unminimize().map_err(|e| e.to_string())?;
    window.show().map_err(|e| e.to_string())?;
    window.set_focus().map_err(|e| e.to_string())
}

#[tauri::command]
fn open_panel(app: AppHandle) -> Result<(), String> {
    show(&app, "panel")
}

#[tauri::command]
fn open_cabinet(app: AppHandle) -> Result<(), String> {
    show(&app, "cabinet")
}

fn config_dir(app: &AppHandle) -> Result<std::path::PathBuf, String> {
    app.path().app_config_dir().map_err(|e| format!("папка настроек: {e}"))
}

#[derive(Serialize)]
struct Connection {
    url: String,
    fingerprint: String,
    token: bool,
}

#[tauri::command]
fn connection(app: AppHandle) -> Result<Connection, String> {
    let s = Settings::load(&config_dir(&app)?);
    Ok(Connection {
        url: s.url,
        fingerprint: s.fingerprint,
        token: settings::token(&config_dir(&app)?).is_some(),
    })
}

#[tauri::command]
fn connect(
    app: AppHandle,
    hub: State<'_, Arc<Hub>>,
    url: String,
    fingerprint: String,
    token: String,
) -> Result<(), String> {
    settings::save_connection(&config_dir(&app)?, &url, &fingerprint, &token)?;
    hub.relink.notify_one();
    Ok(())
}

#[tauri::command]
fn pair(app: AppHandle, hub: State<'_, Arc<Hub>>, key: String) -> Result<(), String> {
    let p = serafima_protocol::pairing::Pairing::parse(&key)?;
    connect(app, hub, p.url, p.fingerprint.unwrap_or_default(), p.token)
}

fn offer_autostart(app: &AppHandle) -> Result<(), String> {
    if cfg!(debug_assertions) {
        return Ok(());
    }
    let dir = config_dir(app)?;
    if Settings::load(&dir).autostart_offered {
        return Ok(());
    }
    app.autolaunch().enable().map_err(|e| e.to_string())?;
    Settings::update(&dir, |s| s.autostart_offered = true)
}

fn place_avatar(window: &tauri::WebviewWindow) -> tauri::Result<()> {
    let logical: LogicalSize<f64> = window.outer_size()?.to_logical(window.scale_factor()?);
    let saved = config_dir(window.app_handle())
        .ok()
        .and_then(|dir| Settings::load(&dir).avatar)
        .filter(|(x, y)| {
            let (cx, cy) = (
                f64::from(*x) + logical.width / 2.0,
                f64::from(*y) + logical.height / 2.0,
            );
            window.available_monitors().unwrap_or_default().iter().any(|m| {
                let area = m.work_area();
                let o: LogicalPosition<f64> = area.position.to_logical(m.scale_factor());
                let s: LogicalSize<f64> = area.size.to_logical(m.scale_factor());
                cx >= o.x && cy >= o.y && cx <= o.x + s.width && cy <= o.y + s.height
            })
        });
    if let Some((x, y)) = saved {
        return window.set_position(LogicalPosition::new(x, y));
    }
    if let Some(monitor) = window.current_monitor()? {
        let area = monitor.work_area();
        let o: LogicalPosition<f64> = area.position.to_logical(monitor.scale_factor());
        let s: LogicalSize<f64> = area.size.to_logical(monitor.scale_factor());
        window.set_position(LogicalPosition::new(
            o.x + s.width - logical.width - MARGIN,
            o.y + s.height - logical.height - MARGIN,
        ))?;
    }
    Ok(())
}

fn remember_avatar(window: &tauri::WebviewWindow, app: AppHandle) {
    let moves = Arc::new(std::sync::atomic::AtomicU64::new(0));
    let moved = window.clone();
    window.on_window_event(move |event| {
        let WindowEvent::Moved(pos) = event else { return };
        let Ok(scale) = moved.scale_factor() else { return };
        let pos: LogicalPosition<f64> = pos.to_logical(scale);
        let (app, moves) = (app.clone(), moves.clone());
        let mine = moves.fetch_add(1, std::sync::atomic::Ordering::SeqCst) + 1;
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(std::time::Duration::from_millis(500)).await;
            if moves.load(std::sync::atomic::Ordering::SeqCst) != mine {
                return;
            }
            let Ok(dir) = config_dir(&app) else { return };
            let spot = Some((pos.x.round() as i32, pos.y.round() as i32));
            if let Err(e) = Settings::update(&dir, |s| s.avatar = spot) {
                eprintln!("положение аватара не сохранилось: {e}");
            }
        });
    });
}

const TOGGLE_KEYS: (Modifiers, Code, &str) = (Modifiers::CONTROL.union(Modifiers::ALT), Code::KeyS, "Ctrl+Alt+S");

struct Shown {
    hidden: std::sync::Mutex<bool>,
    item: MenuItem<tauri::Wry>,
}

fn avatar_item(visible: bool) -> &'static str {
    if visible {
        "Спрятать Симу"
    } else {
        "Показать Симу"
    }
}

fn show_avatar(app: &AppHandle, visible: bool) {
    let shown = app.state::<Shown>();
    if let Some(window) = app.get_webview_window("main") {
        let done = if visible { window.show() } else { window.hide() };
        if let Err(e) = done {
            eprintln!("аватар не переключился: {e}");
        }
    }
    let _ = shown.item.set_text(avatar_item(visible));
}

fn toggle_avatar(app: &AppHandle) {
    let hidden = {
        let shown = app.state::<Shown>();
        let mut hidden = shown.hidden.lock().expect("замок аватара не отравлен");
        *hidden = !*hidden;
        *hidden
    };
    show_avatar(app, !hidden);
    let saved = config_dir(app).and_then(|dir| Settings::update(&dir, |s| s.avatar_hidden = hidden));
    if let Err(e) = saved {
        eprintln!("скрытие аватара не сохранилось: {e}");
    }
}

fn main() {
    let ui_config = match ui::config::UiConfig::from_env() {
        Ok(config) => config,
        Err(reason) => {
            eprintln!("{reason}");
            std::process::exit(2);
        }
    };
    if ui_config.is_some() && ui::config::text_mode_selected() {
        eprintln!("SERAFIMA_UI_CONFIG и SERAFIMA_TEXT_CONFIG выбраны одновременно - отказ запуска");
        std::process::exit(2);
    }
    if let Some(config) = ui_config {
        if let Err(reason) = ui::run(config) {
            eprintln!("{reason}");
            std::process::exit(2);
        }
        return;
    }
    run_legacy();
}

fn run_legacy() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _, event| {
                    if event.state == ShortcutState::Pressed {
                        toggle_avatar(app);
                    }
                })
                .build(),
        )
        .plugin(
            tauri_plugin_window_state::Builder::new()
                .with_denylist(&["main"])
                .with_state_flags(StateFlags::SIZE | StateFlags::POSITION)
                .build(),
        )
        .manage(Arc::new(Hub::default()))
        .manage(Hits::default())
        .manage(Recording::default())
        .invoke_handler(tauri::generate_handler![
            attach,
            send,
            open_panel,
            open_cabinet,
            hit_areas,
            connection,
            connect,
            pair,
            mic_devices,
            mic_settings,
            set_mic,
            mic_start,
            mic_stop,
            mic_cancel
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            app.listen_any("setup", move |event| {
                if event.payload() == "true" {
                    let _ = show(&handle, "panel");
                }
            });
            if let Err(e) = offer_autostart(app.handle()) {
                eprintln!("автозапуск не включился: {e}");
            }
            let window = app
                .get_webview_window("main")
                .expect("окно main описано в tauri.conf.json");
            place_avatar(&window)?;
            window.on_window_event(|event| {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                }
            });
            remember_avatar(&window, app.handle().clone());
            pass_clicks_around(window.clone());
            for label in WINDOWS {
                let window = app
                    .get_webview_window(label)
                    .unwrap_or_else(|| panic!("окно {label} описано в tauri.conf.json"));
                let hidden = window.clone();
                window.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        let _ = hidden.hide();
                    }
                });
            }
            let hidden = Settings::load(&config_dir(app.handle())?).avatar_hidden;
            let item = MenuItem::with_id(app, "avatar", avatar_item(!hidden), true, Some(TOGGLE_KEYS.2))?;
            app.manage(Shown {
                hidden: std::sync::Mutex::new(hidden),
                item: item.clone(),
            });
            if !hidden {
                window.show()?;
            }
            let hub = app.state::<Arc<Hub>>().inner().clone();
            let dir = config_dir(app.handle())?;
            tauri::async_runtime::spawn(hub::run(hub, app.handle().clone(), dir));
            let (mods, key, _) = TOGGLE_KEYS;
            if let Err(e) = app.global_shortcut().register(Shortcut::new(Some(mods), key)) {
                eprintln!("сочетание для аватара занято: {e}");
            }
            let panel = MenuItem::with_id(app, "panel", "Разговор", true, None::<&str>)?;
            let cabinet = MenuItem::with_id(app, "cabinet", "Кабинет", true, None::<&str>)?;
            let link = MenuItem::with_id(app, "link", "Связь с сервером…", true, None::<&str>)?;
            let enabled = app.autolaunch().is_enabled().unwrap_or(false);
            let autostart =
                CheckMenuItem::with_id(app, "autostart", "Запускать при входе", true, enabled, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Выйти", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &item,
                    &PredefinedMenuItem::separator(app)?,
                    &panel,
                    &cabinet,
                    &PredefinedMenuItem::separator(app)?,
                    &link,
                    &autostart,
                    &PredefinedMenuItem::separator(app)?,
                    &quit,
                ],
            )?;
            let tray = TrayIconBuilder::new()
                .tooltip("Серафима")
                .menu(&menu)
                .icon(tauri::image::Image::from_bytes(include_bytes!("../icons/tray.png"))?);
            tray.on_menu_event(move |app, event| match event.id().as_ref() {
                "quit" => app.exit(0),
                "avatar" => toggle_avatar(app),
                "link" => {
                    let _ = show(app, "panel");
                    let _ = app.emit_to("panel", "setup", true);
                }
                "autostart" => {
                    let launch = app.autolaunch();
                    let now = launch.is_enabled().unwrap_or(false);
                    let done = if now { launch.disable() } else { launch.enable() };
                    if let Err(e) = done {
                        eprintln!("автозапуск не переключился: {e}");
                    }
                    let _ = autostart.set_checked(launch.is_enabled().unwrap_or(now));
                }
                label => {
                    let _ = show(app, label);
                }
            })
            .build(app)?;
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("Серафима не запустилась");
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_reply_reaches_only_its_window_and_the_rest_reaches_all() {
        let app = tauri::test::mock_app();
        let heard = Arc::new(std::sync::Mutex::new(vec![]));
        for label in ["main", "panel", "cabinet"] {
            let window = tauri::WebviewWindowBuilder::new(&app, label, Default::default())
                .build()
                .unwrap();
            let heard = heard.clone();
            window.listen("server", move |event| {
                let ev: Value = serde_json::from_str(event.payload()).unwrap();
                heard
                    .lock()
                    .unwrap()
                    .push(format!("{label}: {}", ev["ev"]["type"].as_str().unwrap()));
            });
        }
        route(
            app.handle(),
            Some("panel"),
            &Numbered {
                seq: 1,
                ev: json!({"type": "picture"}),
            },
        );
        route(
            app.handle(),
            None,
            &Numbered {
                seq: 2,
                ev: json!({"type": "said"}),
            },
        );
        let mut heard = heard.lock().unwrap().clone();
        heard.sort();
        assert_eq!(heard, ["cabinet: said", "main: said", "panel: picture", "panel: said"]);
    }

    #[test]
    fn a_question_and_urgent_reach_the_avatar_without_showing_it() {
        let app = tauri::test::mock_app();
        let window = tauri::WebviewWindowBuilder::new(&app, "main", Default::default())
            .visible(false)
            .build()
            .unwrap();
        let heard = Arc::new(std::sync::Mutex::new(vec![]));
        let seen = heard.clone();
        window.listen("server", move |event| {
            let ev: Value = serde_json::from_str(event.payload()).unwrap();
            seen.lock()
                .unwrap()
                .push(ev["ev"]["type"].as_str().unwrap().to_string());
        });
        for (seq, kind) in [(1, "asks"), (2, "urgent")] {
            hub::Windows::server(
                app.handle(),
                None,
                &Numbered {
                    seq,
                    ev: json!({"type": kind, "items": [{"id": 1, "text": "Можно перезапустить сборку?"}]}),
                },
            );
        }
        assert_eq!(*heard.lock().unwrap(), ["asks", "urgent"]);
    }
}

#[cfg(test)]
mod reach_tests {
    use super::reachable;

    #[test]
    fn a_window_left_on_a_missing_monitor_is_not_reachable() {
        let laptop = [(0, 0, 1728, 1117)];
        assert!(reachable((764, 396, 820), &laptop));
        assert!(
            !reachable((1674, -244, 696), &laptop),
            "над экраном, где был второй монитор"
        );
        assert!(
            !reachable((1700, 300, 820), &laptop),
            "за правым краем видна только узкая полоска"
        );
        assert!(reachable(
            (1674, -244, 696),
            &[(0, 0, 1728, 1117), (1200, -1080, 1920, 1080)]
        ));
    }
}

#[cfg(test)]
mod size_tests {
    use super::sizes;

    #[test]
    fn window_sizes_match_the_config() {
        let conf: serde_json::Value = serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        for w in conf["app"]["windows"].as_array().unwrap() {
            let Some((min, normal)) = sizes(w["label"].as_str().unwrap()) else {
                continue;
            };
            let f = |k: &str| w[k].as_f64().unwrap();
            assert_eq!(
                (min, normal),
                ((f("minWidth"), f("minHeight")), (f("width"), f("height"))),
                "{}",
                w["label"]
            );
        }
    }
}

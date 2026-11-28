//! Global shortcut registration and rollback on OS hotkey conflicts.

use serde::{Deserialize, Serialize};
use tauri::AppHandle;
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut};

use super::{TrayRuntime, debug_log};
use crate::ui::UiError;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HotkeyState {
    pub requested: String,
    pub active: Option<String>,
    pub conflict: Option<String>,
}

pub(crate) fn apply_hotkey_with(
    previous: Option<String>,
    requested: &str,
    mut register_fn: impl FnMut(&str) -> Result<(), String>,
    mut unregister_all_fn: impl FnMut(),
) -> Result<HotkeyState, UiError> {
    let trimmed = requested.trim();
    if trimmed.is_empty() {
        return Err(UiError::new("invalid_hotkey", "Сочетание клавиш не может быть пустым"));
    }
    trimmed
        .parse::<Shortcut>()
        .map_err(|_| UiError::new("invalid_hotkey", format!("Некорректное сочетание: {trimmed}")))?;

    unregister_all_fn();
    let state = match register_fn(trimmed) {
        Ok(()) => HotkeyState {
            requested: trimmed.to_string(),
            active: Some(trimmed.to_string()),
            conflict: None,
        },
        Err(err) => {
            debug_log(&format!("hotkey register failed requested={trimmed} err={err}"));
            let restored = previous.and_then(|prev| {
                prev.parse::<Shortcut>()
                    .ok()
                    .filter(|_| register_fn(&prev).is_ok())
                    .map(|_| prev)
            });
            HotkeyState {
                requested: trimmed.to_string(),
                active: restored,
                conflict: Some(format!(
                    "Сочетание {trimmed} занято другим приложением. Выбери другое в настройках."
                )),
            }
        }
    };
    Ok(state)
}

pub(crate) fn apply_hotkey(app: &AppHandle, runtime: &TrayRuntime, requested: &str) -> Result<HotkeyState, UiError> {
    let fallback_hotkey = runtime.prefs.lock().unwrap().hotkey.clone();
    let previous = runtime.hotkey.lock().unwrap().active.clone().or(Some(fallback_hotkey));
    let manager = app.global_shortcut();
    let state = apply_hotkey_with(
        previous,
        requested,
        |sc_str| {
            let parsed: Shortcut = sc_str.parse().map_err(|e| format!("{e}"))?;
            manager.register(parsed).map_err(|e| format!("{e}"))
        },
        || {
            let _ = manager.unregister_all();
        },
    )?;
    *runtime.hotkey.lock().unwrap() = state.clone();
    if let Some(conflict) = state.conflict.as_deref() {
        runtime.record_diagnostic("hotkey", "hotkey_conflict", conflict);
    }
    Ok(state)
}

pub(crate) fn try_register_startup_hotkey(app: &AppHandle, runtime: &TrayRuntime) {
    let requested = runtime.prefs.lock().unwrap().hotkey.clone();
    if let Ok(shortcut) = requested.parse::<Shortcut>() {
        let state = match app.global_shortcut().register(shortcut) {
            Ok(()) => HotkeyState {
                requested: requested.clone(),
                active: Some(requested),
                conflict: None,
            },
            Err(err) => {
                debug_log(&format!("startup hotkey conflict requested={requested} err={err}"));
                runtime.record_diagnostic("hotkey", "startup_hotkey_conflict", &format!("{requested}: {err}"));
                HotkeyState {
                    requested: requested.clone(),
                    active: None,
                    conflict: Some(format!(
                        "Сочетание {requested} занято другим приложением. Выбери другое в настройках."
                    )),
                }
            }
        };
        *runtime.hotkey.lock().unwrap() = state;
    } else {
        runtime.record_diagnostic("hotkey", "invalid_hotkey", &requested);
        *runtime.hotkey.lock().unwrap() = HotkeyState {
            requested: requested.clone(),
            active: None,
            conflict: Some(format!("Некорректное сочетание клавиш: {requested}")),
        };
    }
}

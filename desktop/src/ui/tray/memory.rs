//! Запросы и действия окна памяти поверх каталога личного профиля.

use serde::Deserialize;
use serde_json::{Value, json};
use tauri::State;

use crate::ui::UiError;
use crate::ui::controller::Controller;

const ENGINE: &str = "memory_engine";
const LEDGER: &str = "memory_ledger";

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MemoryAction {
    Correct,
    Revoke,
    Redact,
}

impl MemoryAction {
    fn route(self) -> (&'static str, &'static str, &'static str) {
        match self {
            Self::Correct => (LEDGER, "record_owner_unit", "record_owner_unit_request"),
            Self::Revoke => (ENGINE, "revoke_unit", "revoke_unit_request"),
            Self::Redact => (ENGINE, "redact_unit", "redact_unit_request"),
        }
    }

    fn input(self, unit_id: &str, text: Option<String>) -> Result<Value, UiError> {
        let value = text.as_deref().map(str::trim).unwrap_or_default();
        match self {
            Self::Correct if !value.is_empty() => Ok(json!({
                "target_unit_id": unit_id, "unit_type": "correction", "body_raw": value,
            })),
            Self::Revoke => Ok(json!({"unit_id": unit_id})),
            Self::Redact if !value.is_empty() => Ok(json!({"unit_id": unit_id, "reason": value})),
            _ => Err(UiError::new("bad_request", "Заполни обязательное поле")),
        }
    }
}

#[tauri::command]
pub async fn ui_tray_memory_available(controller: State<'_, Controller>) -> Result<bool, UiError> {
    let catalog = controller.catalog_get().await?;
    Ok([ENGINE, LEDGER]
        .iter()
        .all(|instance| catalog.instance_ids.iter().any(|id| id == instance)))
}

#[tauri::command]
pub async fn ui_tray_memory_list(controller: State<'_, Controller>, input: Value) -> Result<Value, UiError> {
    controller.direct_query(ENGINE, "list", input).await
}

#[tauri::command]
pub async fn ui_tray_memory_get(controller: State<'_, Controller>, unit_id: String) -> Result<Value, UiError> {
    controller
        .direct_query(LEDGER, "get_unit", json!({"unit_id": unit_id}))
        .await
}

#[tauri::command]
pub async fn ui_tray_memory_apply(
    controller: State<'_, Controller>,
    action: MemoryAction,
    unit_id: String,
    text: Option<String>,
    request_id: String,
) -> Result<Value, UiError> {
    let (instance, command, _) = action.route();
    let input = action.input(&unit_id, text)?;
    controller
        .direct_command_with_request(instance, command, input, "none", &request_id)
        .await
}

#[tauri::command]
pub async fn ui_tray_memory_status(
    controller: State<'_, Controller>,
    action: MemoryAction,
    request_id: String,
) -> Result<Value, UiError> {
    let (instance, _, query) = action.route();
    controller
        .direct_query(instance, query, json!({"request_id": request_id}))
        .await
}

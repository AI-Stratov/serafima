use ::tauri::State;
use serde_json::Value;

use super::UiError;
use super::controller::Controller;

#[tauri::command]
pub async fn ui_text_snapshot(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.text_snapshot().await
}

#[tauri::command]
pub async fn ui_text_directory_refresh(controller: State<'_, Controller>) -> Result<Value, UiError> {
    controller.text_directory_refresh().await
}

#[tauri::command]
pub async fn ui_text_submit(
    controller: State<'_, Controller>,
    conversation_id: String,
    text: String,
    mode: Option<String>,
    target_turn_id: Option<String>,
    model_ref: Option<crate::text::wire::ModelRef>,
    operation_key: Option<String>,
) -> Result<Value, UiError> {
    controller
        .text_submit_bound(conversation_id, text, mode, target_turn_id, model_ref, operation_key)
        .await
}

#[tauri::command]
pub async fn ui_text_cancel(
    controller: State<'_, Controller>,
    conversation_id: String,
    turn_id: String,
) -> Result<Value, UiError> {
    controller.text_cancel(conversation_id, turn_id).await
}

#[tauri::command]
pub async fn ui_text_read(
    controller: State<'_, Controller>,
    kind: String,
    conversation_id: String,
    turn_id: Option<String>,
    before_seq: Option<u64>,
    limit: Option<u8>,
) -> Result<Value, UiError> {
    controller
        .text_read(kind, conversation_id, turn_id, before_seq, limit)
        .await
}

#[tauri::command]
pub async fn ui_text_retry(controller: State<'_, Controller>, local_id: String) -> Result<Value, UiError> {
    controller.text_retry(local_id).await
}

#[tauri::command]
pub async fn ui_text_discard(controller: State<'_, Controller>, local_id: String) -> Result<Value, UiError> {
    controller.text_discard(local_id).await
}

#[tauri::command]
pub fn ui_text_subscribe() -> Result<Value, UiError> {
    Ok(serde_json::json!({ "stream": "ui://text-event" }))
}

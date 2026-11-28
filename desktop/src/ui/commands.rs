use ::tauri::State;
use serde_json::Value;

use super::UiError;
use super::bindings::BridgeCtx;
use super::controller::{Controller, DraftKeyWire, PreferenceKeyWire};

#[tauri::command]
pub fn ui_native_capabilities() -> Value {
    serde_json::json!({"version":env!("CARGO_PKG_VERSION"),"features":["ui.command.operation-key.v1","text.submit.operation-key.v1","text.submit.model-ref.v1","ui.preferences.v1","ui.credentials.v2"]})
}

#[tauri::command]
pub fn ui_connection_status(session: State<'_, super::ConnectionSession>) -> Value {
    if session.controller_active {
        return serde_json::json!({"state":"ready","issue":null});
    }
    session
        .bootstrap
        .as_ref()
        .map(|setup| setup.status())
        .unwrap_or_else(|| serde_json::json!({"state":"blocked","issue":"setup_unavailable"}))
}

#[tauri::command]
pub async fn ui_connection_setup(
    session: State<'_, super::ConnectionSession>,
    descriptor: String,
    token: String,
) -> Result<Value, UiError> {
    if session.controller_active {
        return Err(UiError::new("already_configured", "Подключение уже настроено"));
    }
    let setup = session
        .bootstrap
        .as_ref()
        .ok_or_else(|| UiError::new("storage_unavailable", "Настройка подключения недоступна"))?;
    setup
        .configure(crate::distribution::onboarding::ConfigureInput { descriptor, token })
        .await
}

#[tauri::command]
pub fn ui_connection_restart(
    app: ::tauri::AppHandle,
    session: State<'_, super::ConnectionSession>,
) -> Result<(), UiError> {
    if !session.controller_active
        && session
            .bootstrap
            .as_ref()
            .is_some_and(|setup| setup.status()["state"] == "ready")
    {
        app.restart();
    }
    Err(UiError::new(
        "restart_unavailable",
        "Перезапусти Серафиму после настройки подключения",
    ))
}

#[tauri::command]
pub fn ui_support_report(session: State<'_, super::ConnectionSession>) -> Value {
    let path = session.bootstrap.as_ref().and_then(|setup| setup.path.to_str());
    crate::distribution::support_report(path)
}

#[tauri::command]
pub async fn ui_catalog_get(controller: State<'_, Controller>) -> Result<Value, UiError> {
    let state = controller.catalog_get().await?;
    Ok(state.value)
}

#[tauri::command]
pub async fn ui_query(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    query_id: String,
    input: Value,
) -> Result<Value, UiError> {
    controller.query(&ctx, &query_id, input).await
}

#[tauri::command]
pub async fn ui_command(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    command_id: String,
    input: Value,
    expected_resource_revision: Option<String>,
    operation_key: Option<String>,
) -> Result<Value, UiError> {
    controller
        .command_with_key(&ctx, &command_id, input, expected_resource_revision, operation_key)
        .await
}

#[tauri::command]
pub async fn ui_credential_command(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    operation: String,
    input: Value,
) -> Result<Value, UiError> {
    controller.credential_command(&ctx, &operation, input).await
}

fn credential_context(ctx: Value) -> Result<BridgeCtx, UiError> {
    serde_json::from_value(ctx).map_err(|_| UiError::new("bad_request", "Некорректные данные подключения"))
}

#[tauri::command]
pub async fn ui_credential_mutate_v2(
    controller: State<'_, Controller>,
    ctx: Value,
    input: Value,
) -> Result<Value, UiError> {
    controller.credential_mutate_v2(&credential_context(ctx)?, input).await
}

#[tauri::command]
pub async fn ui_credential_receipt_v2(
    controller: State<'_, Controller>,
    ctx: Value,
    input: Value,
) -> Result<Value, UiError> {
    controller.credential_receipt_v2(&credential_context(ctx)?, input).await
}

#[tauri::command]
pub async fn ui_command_status(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    operation_id: String,
) -> Result<Value, UiError> {
    controller.command_status_with_recovery(&ctx, &operation_id).await
}

#[tauri::command]
pub async fn ui_command_retry(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    operation_id: String,
) -> Result<Value, UiError> {
    controller.retry_command(&ctx, &operation_id).await
}

#[tauri::command]
pub async fn ui_docs_read(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    doc_id: String,
    section_id: String,
) -> Result<Value, UiError> {
    controller.docs_read(&ctx, &doc_id, &section_id).await
}

#[tauri::command]
pub fn ui_draft_read(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    key: DraftKeyWire,
) -> Result<Option<Value>, UiError> {
    controller.draft_read(&ctx, &key)
}

#[tauri::command]
pub fn ui_draft_save(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    key: DraftKeyWire,
    value: Value,
    draft_schema_version: String,
) -> Result<(), UiError> {
    controller.draft_save(&ctx, &key, value, draft_schema_version)
}

#[tauri::command]
pub fn ui_draft_delete(controller: State<'_, Controller>, ctx: BridgeCtx, key: DraftKeyWire) -> Result<bool, UiError> {
    controller.draft_delete(&ctx, &key)
}

#[tauri::command]
pub fn ui_preference_read(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    key: PreferenceKeyWire,
) -> Result<Option<Value>, UiError> {
    controller.preference_read(&ctx, &key)
}

#[tauri::command]
pub fn ui_preference_save(
    controller: State<'_, Controller>,
    ctx: BridgeCtx,
    key: PreferenceKeyWire,
    value: Value,
) -> Result<(), UiError> {
    controller.preference_save(&ctx, &key, value)
}

#[tauri::command]
pub fn ui_open_surface(app: ::tauri::AppHandle, surface: Value, context: Value) -> Result<(), UiError> {
    use tauri::Emitter;
    app.emit(
        "ui://open-surface",
        serde_json::json!({"surface": surface, "context": context}),
    )
    .map_err(|e| UiError::new("emit_failed", e.to_string()))
}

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
pub fn ui_product_info(identity: State<'_, Option<crate::distribution::manifest::Identity>>) -> Result<Value, UiError> {
    let identity = identity
        .as_ref()
        .ok_or_else(|| UiError::new("identity_unavailable", "product identity отсутствует"))?;
    serde_json::to_value(identity).map_err(|e| UiError::message(format!("identity: {e}")))
}

#[tauri::command]
pub fn ui_text_subscribe() -> Result<Value, UiError> {
    Ok(serde_json::json!({ "stream": "ui://text-event" }))
}

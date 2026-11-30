//! Telegram allowlist projection and revision-checked settings updates.

use serde::{Deserialize, Serialize};
use serde_json::json;
use tauri::{AppHandle, State};

use super::emit_surfaces;
use crate::ui::UiError;
use crate::ui::controller::Controller;

pub(super) const INSTANCE: &str = "telegram";

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum ChatMode {
    Urgent,
    Digest,
}

#[derive(Deserialize, Serialize)]
struct Chat {
    chat_id: String,
    mode: ChatMode,
    #[serde(skip_serializing_if = "Option::is_none")]
    title: Option<String>,
}

#[derive(Deserialize, Serialize)]
pub(crate) struct TelegramSource {
    managed: bool,
    configured: bool,
    settings_revision: String,
    allowed_chats: Vec<Chat>,
}

#[derive(Deserialize)]
pub(crate) struct TelegramSaveInput {
    settings_revision: String,
    allowed_chats: Vec<Chat>,
}

pub(crate) async fn connection(controller: &Controller) -> Result<TelegramSource, UiError> {
    let status = controller.direct_query(INSTANCE, "connection", json!({})).await?;
    serde_json::from_value(status).map_err(|_| UiError::new("bad_response", "Не удалось прочитать настройки Telegram"))
}

#[tauri::command]
pub(crate) async fn ui_tray_telegram_save(
    app: AppHandle,
    controller: State<'_, Controller>,
    input: TelegramSaveInput,
) -> Result<TelegramSource, UiError> {
    controller
        .direct_command_with_revision(
            INSTANCE,
            "update_settings",
            json!({"allowed_chats": input.allowed_chats}),
            &input.settings_revision,
        )
        .await?;
    emit_surfaces(&app, "tray://sources-changed", json!({"source": INSTANCE}));
    connection(&controller).await
}

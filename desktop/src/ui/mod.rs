pub mod bindings;
pub mod commands;
pub mod config;
pub mod controller;
pub mod credential_v2;
pub mod credentials;
pub(crate) mod draft_policy;
pub(crate) mod draft_transition;
pub mod drafts;
pub mod error;
pub mod journal;
pub mod preferences;
pub(crate) mod text_directory;
pub mod transport;
pub mod tray;

pub use error::UiError;

pub fn run(config: config::UiConfig) -> Result<(), String> {
    let controller = controller::Controller::start(config)?;
    run_with(
        controller,
        None,
        ::tauri::generate_context!["./tauri.ui.conf.json", test = true],
    )
}

pub fn run_with(
    controller: controller::Controller,
    identity: Option<crate::distribution::manifest::Identity>,
    context: ::tauri::Context<::tauri::Wry>,
) -> Result<(), String> {
    run_with_bootstrap(controller, identity, context, None)
}

pub struct ConnectionSession {
    pub bootstrap: Option<crate::distribution::onboarding::Bootstrap>,
    pub controller_active: bool,
}

pub fn run_with_bootstrap(
    controller: controller::Controller,
    identity: Option<crate::distribution::manifest::Identity>,
    context: ::tauri::Context<::tauri::Wry>,
    bootstrap: Option<crate::distribution::onboarding::Bootstrap>,
) -> Result<(), String> {
    let text_events = controller.text_events();
    ::tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .setup(move |app| {
            let mut events = text_events;
            let handle = app.handle().clone();
            ::tauri::async_runtime::spawn(async move {
                use ::tauri::Emitter;
                loop {
                    match events.recv().await {
                        Ok(value) => {
                            let _ = handle.emit("ui://text-event", value);
                        }
                        Err(::tokio::sync::broadcast::error::RecvError::Lagged(dropped)) => {
                            let _ = handle.emit("ui://text-event", ::serde_json::json!({ "gap": dropped }));
                        }
                        Err(::tokio::sync::broadcast::error::RecvError::Closed) => break,
                    }
                }
            });
            Ok(())
        })
        .manage(controller)
        .manage(identity)
        .manage(ConnectionSession {
            bootstrap,
            controller_active: true,
        })
        .invoke_handler(::tauri::generate_handler![
            commands::ui_native_capabilities,
            commands::ui_catalog_get,
            commands::ui_query,
            commands::ui_command,
            commands::ui_credential_command,
            commands::ui_credential_mutate_v2,
            commands::ui_credential_receipt_v2,
            commands::ui_command_status,
            commands::ui_command_retry,
            commands::ui_docs_read,
            commands::ui_draft_read,
            commands::ui_draft_save,
            commands::ui_draft_delete,
            commands::ui_preference_read,
            commands::ui_preference_save,
            commands::ui_open_surface,
            commands::ui_text_snapshot,
            commands::ui_text_directory_refresh,
            commands::ui_text_submit,
            commands::ui_text_cancel,
            commands::ui_text_read,
            commands::ui_text_retry,
            commands::ui_text_discard,
            commands::ui_product_info,
            commands::ui_text_subscribe,
            commands::ui_connection_status,
            commands::ui_connection_setup,
            commands::ui_connection_restart,
            commands::ui_support_report,
        ])
        .run(context)
        .map_err(|e| format!("tauri: {e}"))
}

pub fn run_setup(
    bootstrap: crate::distribution::onboarding::Bootstrap,
    identity: crate::distribution::manifest::Identity,
    context: ::tauri::Context<::tauri::Wry>,
) -> Result<(), String> {
    ::tauri::Builder::default()
        .manage(Some(identity))
        .manage(ConnectionSession {
            bootstrap: Some(bootstrap),
            controller_active: false,
        })
        .invoke_handler(::tauri::generate_handler![
            commands::ui_native_capabilities,
            commands::ui_product_info,
            commands::ui_connection_status,
            commands::ui_connection_setup,
            commands::ui_connection_restart,
            commands::ui_support_report,
        ])
        .run(context)
        .map_err(|_| "Не удалось открыть окно настройки".to_string())
}

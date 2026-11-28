use std::path::Path;
use std::time::Duration;

use serafima_ui_driver_harness::ui::bindings::BridgeCtx;
use serafima_ui_driver_harness::ui::controller::{Controller, DraftKeyWire};
use serafima_ui_driver_harness::ui_text_gateway::UiTextGateway;
use serde_json::{Value, json};

async fn snapshot_when(controller: &Controller, connected: bool) -> Value {
    tokio::time::timeout(Duration::from_secs(10), async {
        loop {
            let value = controller.text_snapshot().await.unwrap();
            if value["connected"] == connected {
                return value;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap()
}

async fn released(base: &Path) {
    tokio::time::timeout(Duration::from_secs(3), async {
        loop {
            let ready = [base.join("text-client.lock"), base.join("text/text-client.lock")]
                .iter()
                .all(|path| std::fs::File::open(path).unwrap().try_lock().is_ok());
            if ready {
                return;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn authenticated_directory_survives_draft_only_cold_reopen_in_public_snapshot() {
    let base = std::env::temp_dir().join(format!(
        "cold-directory-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let gateway = UiTextGateway::spawn(&base.join("gateway"), &base.join("data"));
    let config = gateway.config.clone();
    let profile = r#"{"client_instances":[{"instance_id":"local","bindings":{}}]}"#;
    let controller = Controller::start_with_profile(config.clone(), profile).unwrap();
    let seed = snapshot_when(&controller, true).await;
    let ctx: BridgeCtx = serde_json::from_value(json!({
        "owner":{"source":"client","instance_id":"local"},"binding":null,"catalog_token":null
    }))
    .unwrap();
    let key: DraftKeyWire = serde_json::from_value(json!({
        "surface":{"kind":"surface","local_id":"conversation"},
        "context_contract":"ui.empty.v1","scope_key":"assistant:a"
    }))
    .unwrap();
    let text = "Несохранённое поручение\nВторая строка без submit";
    controller
        .draft_save(&ctx, &key, json!({"text":text}), "1".into())
        .unwrap();
    let draft_bytes = std::fs::read(config.data_dir.join("drafts.json")).unwrap();
    gateway.shutdown().await;
    let disconnected = snapshot_when(&controller, false).await;
    drop(controller);
    released(&config.data_dir).await;
    let reopened = Controller::start_with_profile(config.clone(), profile).unwrap();
    let cold = snapshot_when(&reopened, false).await;
    let draft = reopened.draft_read(&ctx, &key).unwrap().unwrap();
    drop(reopened);
    released(&config.data_dir).await;
    assert!(seed["commands"].as_array().unwrap().is_empty());
    assert!(cold["commands"].as_array().unwrap().is_empty());
    assert!(cold["hello"].is_null());
    assert_eq!(cold["remembered_directory"], seed["hello"]);
    assert_eq!(disconnected["remembered_directory"], seed["hello"]);
    assert!(disconnected["hello"].is_null());
    assert_eq!(draft["value"], json!({"text":text}));
    assert_eq!(std::fs::read(config.data_dir.join("drafts.json")).unwrap(), draft_bytes);
    std::fs::remove_dir_all(base).unwrap();
}

#[tokio::test(flavor = "multi_thread")]
async fn cache_write_failure_keeps_authenticated_live_hello_and_outbox_usable() {
    let base = std::env::temp_dir().join(format!(
        "directory-write-failure-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let gateway = UiTextGateway::spawn(&base.join("gateway"), &base.join("data"));
    let config = gateway.config.clone();
    std::fs::create_dir_all(config.data_dir.join("text/.known-directory.json_tmp")).unwrap();
    let cache = config.data_dir.join("text/known-directory.json");
    std::fs::write(&cache, "preserved invalid prior bytes").unwrap();
    let controller = Controller::start_with_profile(config.clone(), r#"{"client_instances":[]}"#).unwrap();
    let live = snapshot_when(&controller, true).await;
    let local = controller
        .text_submit("a".into(), "local durable input".into(), Some("queued".into()), None)
        .await
        .unwrap();
    let after = controller.text_snapshot().await.unwrap();
    gateway.shutdown().await;
    drop(controller);
    released(&config.data_dir).await;
    assert_eq!(live["remembered_directory"], live["hello"]);
    assert!(!live["hello"].is_null());
    assert_eq!(
        std::fs::read_to_string(&cache).unwrap(),
        "preserved invalid prior bytes"
    );
    assert_eq!(after["commands"][0]["local_id"], local["local_id"]);
    assert!(config.data_dir.join("text/text-outbox.json").is_file());
    std::fs::remove_dir_all(base).unwrap();
}

use std::time::Duration;

use serafima_text_driver_harness::test_support::init_crypto;
use serafima_ui_driver_harness::ui::bindings::{BridgeCtx, OwnerRef};
use serafima_ui_driver_harness::ui::config::UiConfig;
use serafima_ui_driver_harness::ui::controller::{Controller, DraftKeyWire};
use serde_json::json;

#[tokio::test(flavor = "multi_thread")]
async fn local_state_survives_cold_start_without_a_backend_catalog() {
    init_crypto();
    let base = std::env::temp_dir().join(format!(
        "ui-offline-local-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&base).unwrap();
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let token = base.join("token");
    std::fs::write(&token, "isolated-offline-fixture").unwrap();
    let config = UiConfig {
        text_protocol: serafima_ui_driver_harness::text::wire::TextProtocol::V1,
        server_id: "offline-fixture".into(),
        url: format!("wss://127.0.0.1:{port}/ui/v1/ws"),
        fingerprint: "0".repeat(64),
        token_file: token,
        data_dir: base.join("data"),
        product_profile_id: "local".into(),
    };
    let profile = r#"{"client_instances":[{"instance_id":"local","bindings":{}}]}"#;
    let ctx: BridgeCtx = serde_json::from_value(json!({
        "owner": {"source": "client", "instance_id": "local"}, "binding": null, "catalog_token": null
    }))
    .unwrap();
    let key: DraftKeyWire = serde_json::from_value(json!({
        "surface": {"kind": "surface", "local_id": "conversation"},
        "context_contract": "ui.empty.v1", "scope_key": "assistant:a"
    }))
    .unwrap();
    let controller = Controller::start_with_profile(config.clone(), profile).unwrap();
    let error = tokio::time::timeout(Duration::from_secs(10), controller.catalog_get())
        .await
        .unwrap()
        .unwrap_err();
    assert_eq!(error.code, "disconnected");
    assert!(error.message.contains("Connection refused"), "{}", error.message);
    controller
        .draft_save(&ctx, &key, json!({"text": "durable draft"}), "1".into())
        .unwrap();
    let submitted = controller
        .text_submit("a".into(), "offline input".into(), Some("queued".into()), None)
        .await
        .unwrap();
    let first = controller.text_snapshot().await.unwrap();
    assert_eq!(first["connected"], false);
    assert!(first["hello"].is_null());
    assert_eq!(first["commands"][0]["state"], "pending");
    assert_eq!(first["commands"][0]["local_id"], submitted["local_id"]);
    let unknown = BridgeCtx {
        owner: OwnerRef::Client {
            instance_id: "unknown".into(),
        },
        ..ctx.clone()
    };
    assert_eq!(
        controller
            .draft_save(&unknown, &key, json!("wrong"), "1".into())
            .unwrap_err()
            .code,
        "unknown_instance"
    );
    let foreign = BridgeCtx {
        owner: OwnerRef::Backend {
            server_id: "foreign".into(),
            instance_id: "backend".into(),
        },
        ..ctx.clone()
    };
    assert_eq!(
        controller
            .draft_save(&foreign, &key, json!("wrong"), "1".into())
            .unwrap_err()
            .code,
        "wrong_server"
    );
    drop(controller);

    let reopened = Controller::start_with_profile(config, profile).unwrap();
    assert_eq!(
        reopened.draft_read(&ctx, &key).unwrap().unwrap()["value"],
        json!({"text": "durable draft"})
    );
    let cold = reopened.text_snapshot().await.unwrap();
    assert_eq!(cold["connected"], false);
    assert!(cold["hello"].is_null());
    assert_eq!(cold["commands"].as_array().unwrap().len(), 1);
    assert_eq!(cold["commands"][0]["local_id"], submitted["local_id"]);
    assert_eq!(
        reopened.query(&ctx, "query", json!({})).await.unwrap_err().code,
        "catalog_required"
    );
    drop(reopened);
    std::fs::remove_dir_all(base).unwrap();
}

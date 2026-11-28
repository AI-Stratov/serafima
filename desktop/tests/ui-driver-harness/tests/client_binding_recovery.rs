use std::sync::Arc;
use std::time::Duration;

use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::{Stand, case_input, wait_for};
use serafima_ui_driver_harness::ui::bindings::{BackendBinding, BridgeCtx, OwnerRef};
use serafima_ui_driver_harness::ui::controller::Controller;
use serde_json::{Value, json};

async fn recover_for(owner: &str, legacy: bool) {
    let stand = Stand::spawn(if legacy {
        "legacy-client-binding"
    } else {
        "new-client-binding"
    });
    stand.gateway.set_command_behavior(CommandBehavior::CommitThenCut);
    let profile = json!({"client_instances":[{"instance_id":owner,"bindings":{
        "primary":{"endpoint":"primary","instance_id":"formatter_a"},
        "other":{"endpoint":"primary","instance_id":"formatter_b"}
    }}]})
    .to_string();
    let controller = Arc::new(Controller::start_with_profile(stand.gateway.config.clone(), &profile).unwrap());
    let catalog = controller.catalog_get().await.unwrap();
    let ctx = BridgeCtx {
        owner: OwnerRef::Client {
            instance_id: owner.into(),
        },
        binding: Some(BackendBinding {
            endpoint: "primary".into(),
            instance_id: "formatter_a".into(),
        }),
        catalog_token: Some(catalog.revision),
    };
    let task = tokio::spawn({
        let controller = controller.clone();
        let ctx = ctx.clone();
        async move {
            controller
                .command(&ctx, "set_case", case_input("bound"), Some("s1".into()))
                .await
        }
    });
    assert!(wait_for(|| stand.gateway.writer_calls().len() == 1, Duration::from_secs(5)).await);
    task.abort();
    let _ = task.await;
    drop(controller);
    let path = stand.data_dir.join("commands.json");
    let mut journal: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    assert_eq!(journal["version"], 1);
    assert_eq!(journal["records"][0]["binding"]["instance_id"], "formatter_a");
    if legacy {
        journal["records"][0].as_object_mut().unwrap().remove("binding");
        std::fs::write(&path, serde_json::to_vec(&journal).unwrap()).unwrap();
    }
    let operation_id = journal["records"][0]["operation_id"].as_str().unwrap();
    let reopened = Controller::start_with_profile(stand.gateway.config.clone(), &profile).unwrap();
    let catalog = reopened.catalog_get().await.unwrap();
    let local = BridgeCtx {
        binding: None,
        catalog_token: Some(catalog.revision),
        ..ctx.clone()
    };
    assert_eq!(
        reopened.command_status(&local, operation_id).await.unwrap()["status"],
        "unknown"
    );
    let foreign = BridgeCtx {
        binding: Some(BackendBinding {
            endpoint: "primary".into(),
            instance_id: "formatter_b".into(),
        }),
        ..local.clone()
    };
    assert_eq!(
        reopened.recover_command(&foreign, operation_id).await.unwrap_err().code,
        "forbidden"
    );
    assert_eq!(
        reopened.retry_command(&foreign, operation_id).await.unwrap_err().code,
        "forbidden"
    );
    assert_eq!(
        reopened.command_status(&foreign, operation_id).await.unwrap_err().code,
        "forbidden"
    );
    let recovered = tokio::time::timeout(
        Duration::from_secs(5),
        reopened.command_status_with_recovery(&local, operation_id),
    )
    .await
    .unwrap()
    .unwrap();
    assert_eq!(recovered["status"], "known", "{recovered}");
    assert_eq!(recovered["receipt"]["request_id"], journal["records"][0]["request_id"]);
    assert_eq!(stand.gateway.writer_calls().len(), 1);
    drop(reopened);
}

#[tokio::test(flavor = "multi_thread")]
async fn client_targets_and_legacy_receipts_recover_without_cross_binding_replay() {
    recover_for("cabinet_a", false).await;
    recover_for("formatter_a", true).await;
}

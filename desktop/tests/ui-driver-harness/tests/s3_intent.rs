use std::sync::Arc;

use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input, wait_for};

fn journal_records(data_dir: &std::path::Path) -> Vec<serde_json::Value> {
    let raw = std::fs::read_to_string(data_dir.join("commands.json")).expect("commands.json");
    let parsed: serde_json::Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"].as_array().cloned().unwrap_or_default()
}

#[tokio::test(flavor = "multi_thread")]
async fn changed_definition_and_other_owner_block_retry_forwarding() {
    let stand = Stand::spawn("s3-intent");
    stand.gateway.set_command_behavior(CommandBehavior::CommitThenCut);
    let controller = Arc::new(stand.start_controller());
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let command = tokio::spawn({
        let controller = Arc::clone(&controller);
        let ctx = ctx.clone();
        async move {
            controller
                .command(&ctx, "set_case", case_input("потерялась"), Some("s1".into()))
                .await
        }
    });
    assert!(
        wait_for(
            || !stand.gateway.writer_calls().is_empty(),
            std::time::Duration::from_secs(5)
        )
        .await,
        "сервер не получил кадр команды"
    );
    command.abort();
    let _ = command.await;
    drop(controller);
    let restarted = Arc::new(stand.start_controller());
    let record = journal_records(&stand.data_dir)
        .into_iter()
        .find(|r| r["input"] == serde_json::json!({"case_text": "потерялась"}))
        .expect("запись команды");
    assert_eq!(record["status"], "unknown");
    let operation_id = record["operation_id"].as_str().unwrap().to_string();
    let calls_before = stand.gateway.writer_calls().len();

    stand.gateway.set_command_behavior(CommandBehavior::Commit);
    stand.gateway.bump_catalog();
    let catalog2 = restarted.catalog_get().await.expect("catalog 2");
    let ctx2 = backend_ctx("formatter_a", &catalog2.revision);
    let err = restarted
        .retry_command(&ctx2, &operation_id)
        .await
        .expect_err("изменённое определение должно блокировать retry");
    assert_eq!(err.code, "replay_mismatch", "{err:?}");
    assert_eq!(
        stand.gateway.writer_calls().len(),
        calls_before,
        "при replay_mismatch кадр не уходит"
    );

    let ctx_other = backend_ctx("formatter_b", &catalog2.revision);
    let err = restarted
        .retry_command(&ctx_other, &operation_id)
        .await
        .expect_err("чужой owner не должен форвардить intent");
    assert_eq!(err.code, "forbidden", "{err:?}");
    assert_eq!(stand.gateway.writer_calls().len(), calls_before);

    let status = restarted.command_status(&ctx2, &operation_id).await.expect("status");
    assert_eq!(status["status"], "unknown", "record: {status}");
}

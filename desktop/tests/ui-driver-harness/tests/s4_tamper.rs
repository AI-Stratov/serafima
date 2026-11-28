use std::sync::Arc;

use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input, wait_for};

fn journal_records(data_dir: &std::path::Path) -> Vec<serde_json::Value> {
    let raw = std::fs::read_to_string(data_dir.join("commands.json")).expect("commands.json");
    let parsed: serde_json::Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"].as_array().cloned().unwrap_or_default()
}

fn tamper(data_dir: &std::path::Path, field: &str, value: &str) {
    let path = data_dir.join("commands.json");
    let raw = std::fs::read_to_string(&path).expect("commands.json");
    let mut parsed: serde_json::Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"][0][field] = serde_json::Value::String(value.to_string());
    std::fs::write(&path, serde_json::to_string(&parsed).expect("json")).expect("write");
}

#[tokio::test(flavor = "multi_thread")]
async fn tampered_journal_rejects_retry_without_wipe() {
    let stand = Stand::spawn("s4-tamper");
    stand.gateway.set_command_behavior(CommandBehavior::CommitThenCut);
    let controller = Arc::new(stand.start_controller());
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let command = tokio::spawn({
        let controller = Arc::clone(&controller);
        let ctx = ctx.clone();
        async move {
            controller
                .command(&ctx, "set_case", case_input("пропала"), Some("s1".into()))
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

    tamper(&stand.data_dir, "definition_hash", "tampered-hash");
    let restarted = Arc::new(stand.start_controller());
    let record = &journal_records(&stand.data_dir)[0];
    assert_eq!(record["status"], "unknown");
    let operation_id = record["operation_id"].as_str().unwrap().to_string();
    let calls_before = stand.gateway.writer_calls().len();

    stand.gateway.set_command_behavior(CommandBehavior::Commit);
    let catalog2 = restarted.catalog_get().await.expect("catalog 2");
    let ctx2 = backend_ctx("formatter_a", &catalog2.revision);
    let err = restarted
        .retry_command(&ctx2, &operation_id)
        .await
        .expect_err("tampered definition должен блокировать retry");
    assert_eq!(err.code, "replay_mismatch", "{err:?}");
    assert_eq!(
        stand.gateway.writer_calls().len(),
        calls_before,
        "при replay_mismatch кадр не уходит"
    );

    let records = journal_records(&stand.data_dir);
    assert_eq!(records.len(), 1, "запись не потеряна");
    assert_eq!(records[0]["definition_hash"], "tampered-hash");
    assert_eq!(records[0]["status"], "unknown");
    drop(restarted);

    tamper(&stand.data_dir, "operation_id", "op-tampered");
    let again = Arc::new(stand.start_controller());
    again.catalog_get().await.expect("catalog 3");
    let err = again
        .retry_command(&ctx2, &operation_id)
        .await
        .expect_err("чужой operation_id не должен находиться");
    assert_eq!(err.code, "unknown_operation", "{err:?}");
    let records = journal_records(&stand.data_dir);
    assert_eq!(records.len(), 1, "журнал цел после unknown_operation");
    assert_eq!(records[0]["operation_id"], "op-tampered");
}

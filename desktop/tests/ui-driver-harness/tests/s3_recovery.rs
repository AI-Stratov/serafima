use std::sync::Arc;

use serde_json::Value;
use serde_json::json;

use serafima_ui_driver_harness::fake_gateway::{CommandBehavior, RecoveryBehavior};
use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input, wait_for};

fn journal_records(data_dir: &std::path::Path) -> Vec<Value> {
    let raw = std::fs::read_to_string(data_dir.join("commands.json")).expect("commands.json");
    let parsed: Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"].as_array().cloned().unwrap_or_default()
}

#[tokio::test(flavor = "multi_thread")]
async fn s3_recovery_lifecycle() {
    let stand = Stand::spawn("s3");

    stand.gateway.set_command_behavior(CommandBehavior::CommitThenCut);
    let controller = stand.start_controller();
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let controller = Arc::new(controller);
    let command = tokio::spawn({
        let controller = controller.clone();
        let ctx = ctx.clone();
        async move {
            controller
                .command(&ctx, "set_case", case_input("резание"), Some("s1".into()))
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
    assert_eq!(stand.gateway.writer_calls().len(), 1);

    command.abort();
    let _ = command.await;
    drop(controller);
    let records = journal_records(&stand.data_dir);
    assert_eq!(records.len(), 1);
    assert_eq!(records[0]["status"], "pending");
    let original_request_id = records[0]["request_id"].as_str().unwrap().to_string();
    let operation_id = records[0]["operation_id"].as_str().unwrap().to_string();

    let restarted = Arc::new(stand.start_controller());
    let records = journal_records(&stand.data_dir);
    assert_eq!(records[0]["status"], "unknown");
    assert_eq!(stand.gateway.writer_calls().len(), 1, "reopen не resend");

    stand.gateway.set_recovery_behavior(RecoveryBehavior::Known);
    let catalog = tokio::time::timeout(std::time::Duration::from_secs(5), restarted.catalog_get())
        .await
        .expect("catalog timeout")
        .expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let status = tokio::time::timeout(
        std::time::Duration::from_secs(5),
        restarted.recover_command(&ctx, &operation_id),
    )
    .await
    .expect("recovery timeout")
    .expect("recovery");
    assert_eq!(status["status"], "known", "recovery: {status}");
    assert_eq!(
        status["receipt"]["request_id"],
        Value::String(original_request_id.clone())
    );
    assert_eq!(status["receipt"]["resource_revision"], "s2");
    assert_eq!(stand.gateway.writer_calls().len(), 1, "recovery без повторной отправки");

    stand.gateway.set_command_behavior(CommandBehavior::CutBeforeResponse);
    let second = tokio::spawn({
        let controller = restarted.clone();
        let ctx = ctx.clone();
        async move {
            controller
                .command(&ctx, "set_case", case_input("вторая"), Some("s2".into()))
                .await
        }
    });
    assert!(
        wait_for(
            || stand.gateway.writer_calls().len() == 2,
            std::time::Duration::from_secs(5)
        )
        .await,
        "вторая команда не дошла"
    );
    second.abort();
    let _ = second.await;
    drop(restarted);

    let restarted_again = Arc::new(stand.start_controller());
    let catalog2 = restarted_again.catalog_get().await.expect("catalog 2");
    let ctx = backend_ctx("formatter_a", &catalog2.revision);
    let records = journal_records(&stand.data_dir);
    let second_record = records
        .iter()
        .find(|r| r["input"] == json!({"case_text": "вторая"}))
        .cloned();
    let Some(second_record) = second_record else {
        panic!("нет второй записи: {records:?}");
    };
    assert_eq!(second_record["status"], "unknown");
    let second_operation = second_record["operation_id"].as_str().unwrap().to_string();
    let status = tokio::time::timeout(
        std::time::Duration::from_secs(5),
        restarted_again.recover_command(&ctx, &second_operation),
    )
    .await
    .expect("recovery2 timeout")
    .expect("recovery 2");
    assert_eq!(status["status"], "unknown");
    assert_eq!(stand.gateway.writer_calls().len(), 2);
}

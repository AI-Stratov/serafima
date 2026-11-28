use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input};

fn journal_records(data_dir: &std::path::Path) -> Vec<serde_json::Value> {
    let raw = std::fs::read_to_string(data_dir.join("commands.json")).expect("commands.json");
    let parsed: serde_json::Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"].as_array().cloned().unwrap_or_default()
}

#[tokio::test(flavor = "multi_thread")]
async fn committed_then_service_error_remains_unknown() {
    let stand = Stand::spawn("external-unknown");
    let controller = stand.start_controller();
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let known = controller
        .command(&ctx, "set_case", case_input("first"), Some("s1".into()))
        .await
        .expect("first result");
    assert_eq!(known["status"], "known");

    stand.gateway.set_command_behavior(CommandBehavior::ServiceError);
    let catalog = controller.catalog_get().await.expect("fresh catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let outcome = controller
        .command(&ctx, "set_case", case_input("second"), Some("s2".into()))
        .await
        .expect("service result");
    assert_eq!(stand.gateway.writer_calls().len(), 2);
    assert_eq!(
        outcome["status"], "unknown",
        "a committed writer returned a service error: {outcome}"
    );
    let record = journal_records(&stand.data_dir)
        .into_iter()
        .find(|r| r["input"] == serde_json::json!({"case_text": "second"}))
        .expect("запись второй команды");
    assert_eq!(record["status"], "unknown");
    let operation_id = record["operation_id"].as_str().unwrap().to_string();
    let request_id = record["request_id"].as_str().unwrap().to_string();

    stand.gateway.set_command_behavior(CommandBehavior::Commit);
    let retried = controller.retry_command(&ctx, &operation_id).await.expect("retry");
    assert_eq!(retried["status"], "known", "retry: {retried}");
    assert_eq!(
        retried["receipt"]["request_id"],
        serde_json::Value::String(request_id.clone())
    );
    assert_eq!(retried["receipt"]["resource_revision"], "s3");
    assert_eq!(stand.gateway.writer_calls().len(), 3);

    stand.gateway.set_command_behavior(CommandBehavior::ServiceError);
    let catalog = controller.catalog_get().await.expect("fresh catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let outcome = controller
        .command(&ctx, "set_case", case_input("third"), Some("s3".into()))
        .await
        .expect("service result");
    assert_eq!(outcome["status"], "unknown", "third: {outcome}");
    assert_eq!(stand.gateway.writer_calls().len(), 4);
    let record = journal_records(&stand.data_dir)
        .into_iter()
        .find(|r| r["input"] == serde_json::json!({"case_text": "third"}))
        .expect("запись третьей команды");
    assert_eq!(record["status"], "unknown");
    let third_operation = record["operation_id"].as_str().unwrap().to_string();
    let third_request = record["request_id"].as_str().unwrap().to_string();
    drop(controller);

    let restarted = stand.start_controller();
    let catalog = restarted.catalog_get().await.expect("fresh catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let status = restarted
        .recover_command(&ctx, &third_operation)
        .await
        .expect("recovery");
    assert_eq!(status["status"], "known", "recovery: {status}");
    assert_eq!(
        status["receipt"]["request_id"],
        serde_json::Value::String(third_request)
    );
    assert_eq!(stand.gateway.writer_calls().len(), 4, "recovery без повторной отправки");
}

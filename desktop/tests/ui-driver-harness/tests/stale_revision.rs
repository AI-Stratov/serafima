use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input};

fn journal_records(data_dir: &std::path::Path) -> Vec<serde_json::Value> {
    let raw = std::fs::read_to_string(data_dir.join("commands.json")).expect("commands.json");
    let parsed: serde_json::Value = serde_json::from_str(&raw).expect("commands.json json");
    parsed["records"].as_array().cloned().unwrap_or_default()
}

#[tokio::test(flavor = "multi_thread")]
async fn stale_revision_rejection_stays_blocked_without_recovery() {
    let stand = Stand::spawn("stale-blocked");
    let controller = stand.start_controller();
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);

    stand.gateway.set_command_behavior(CommandBehavior::StaleRevision);
    let outcome = controller
        .command(&ctx, "set_case", case_input("stale"), Some("s0".into()))
        .await
        .expect("stale result");
    assert_eq!(outcome["status"], "blocked", "сервер отказал до применения: {outcome}");
    assert!(String::from(outcome["error"].as_str().unwrap_or_default()).contains("stale_revision"));
    assert_eq!(stand.gateway.writer_calls().len(), 1, "writer получил кадр");
    let record = journal_records(&stand.data_dir)
        .into_iter()
        .find(|r| r["input"] == serde_json::json!({"case_text": "stale"}))
        .expect("запись команды");
    assert_eq!(record["status"], "blocked");
    let operation_id = record["operation_id"].as_str().unwrap().to_string();
    drop(controller);

    let restarted = stand.start_controller();
    let catalog = restarted.catalog_get().await.expect("fresh catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let recovery = restarted.recover_command(&ctx, &operation_id).await;
    assert!(
        recovery.is_err(),
        "recovery неприменимой команды недоступен: {recovery:?}"
    );
    let status = restarted.command_status(&ctx, &operation_id).await.expect("status");
    assert_eq!(
        status["status"], "blocked",
        "после reopen запись остаётся blocked: {status}"
    );
    assert_eq!(stand.gateway.writer_calls().len(), 1, "recovery не отправляет команду");
}

use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input};
use serafima_ui_driver_harness::ui::journal::{BeginIntent, Journal};
use serde_json::Value;

#[tokio::test(flavor = "multi_thread")]
async fn cold_keyed_intent_before_send_waits_for_explicit_retry_and_keeps_one_frozen_request() {
    let stand = Stand::spawn("keyed-before-send");
    let controller = stand.start_controller();
    let catalog = controller.catalog_get().await.unwrap();
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let definition = catalog.value["command_definitions"]
        .as_array()
        .unwrap()
        .iter()
        .find(|row| row["instance_id"] == "formatter_a" && row["command_id"] == "set_case")
        .unwrap()["definition_sha256"]
        .as_str()
        .unwrap()
        .to_string();
    drop(controller);

    let owner = ctx.owner.group();
    let input = case_input("draft persisted before network");
    let mut journal = Journal::open(&stand.data_dir).unwrap();
    let (operation_id, request_id, created) = journal
        .begin_keyed_bound(
            BeginIntent {
                server_id: &stand.gateway.config.server_id,
                owner: &owner,
                command_id: "set_case",
                input: input.clone(),
                expected_resource_revision: Some("s1".into()),
                definition_hash: definition,
                binding: ctx.binding.clone(),
            },
            Some("provision-draft-1".into()),
        )
        .unwrap();
    assert!(created);
    drop(journal);

    let reopened = stand.start_controller();
    let catalog = reopened.catalog_get().await.unwrap();
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let status = reopened
        .command_with_key(
            &ctx,
            "set_case",
            input.clone(),
            Some("s1".into()),
            Some("provision-draft-1".into()),
        )
        .await
        .unwrap();
    assert_eq!(status["status"], "unknown");
    assert_eq!(status["operation_id"], operation_id);
    assert!(
        stand.gateway.writer_calls().is_empty(),
        "cold read/recovery does not send"
    );

    let retried = reopened.retry_command(&ctx, &operation_id).await.unwrap();
    assert_eq!(retried["status"], "known");
    assert_eq!(retried["receipt"]["request_id"], request_id);
    assert_eq!(retried["receipt"]["input"], input);
    assert_eq!(retried["receipt"]["before_revision"], "s1");
    let calls = stand.gateway.writer_calls();
    assert_eq!(calls.len(), 1);
    let sent: Value = serde_json::from_str(calls[0].strip_prefix("command:").unwrap()).unwrap();
    assert_eq!(sent["request_id"], request_id);
    assert_eq!(sent["input"], input);
    assert_eq!(sent["expected_resource_revision"], "s1");

    let repeated = reopened
        .command_with_key(
            &ctx,
            "set_case",
            input,
            Some("s1".into()),
            Some("provision-draft-1".into()),
        )
        .await
        .unwrap();
    assert_eq!(repeated["status"], "known");
    assert_eq!(repeated["operation_id"], operation_id);
    assert_eq!(stand.gateway.writer_calls().len(), 1);
}

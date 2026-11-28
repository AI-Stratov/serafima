use serafima_ui_driver_harness::test_support::{Stand, backend_ctx, case_input};
use serde_json::json;

#[tokio::test(flavor = "multi_thread")]
async fn s4_integrity() {
    let stand = Stand::spawn("s4");

    let holder = stand.start_controller();
    let _catalog = holder.catalog_get().await.expect("catalog");
    assert!(
        stand.try_start_controller().is_err(),
        "второй writer должен быть отвергнут блокировкой каталога"
    );
    assert!(stand.gateway.writer_calls().is_empty());
    drop(holder);

    std::fs::write(stand.data_dir.join("commands.json"), "{битый json").expect("write junk");
    assert!(
        stand.try_start_controller().is_err(),
        "битый commands.json должен остановить Controller::start"
    );
    assert_eq!(
        std::fs::read_to_string(stand.data_dir.join("commands.json")).expect("read"),
        "{битый json"
    );

    std::fs::write(
        stand.data_dir.join("commands.json"),
        json!({"version": 1, "records": []}).to_string(),
    )
    .expect("reset journal");

    stand.gateway.bump_catalog();
    let controller = stand.start_controller();
    let catalog = controller.catalog_get().await.expect("catalog");
    let ctx = backend_ctx("formatter_a", &catalog.revision);
    let mut permissions = std::fs::metadata(&stand.data_dir).expect("meta").permissions();
    permissions.set_readonly(true);
    std::fs::set_permissions(&stand.data_dir, permissions).expect("chmod");
    let failed = controller
        .command(&ctx, "set_case", case_input("не дойти"), Some("s1".into()))
        .await;
    let mut permissions = std::fs::metadata(&stand.data_dir).expect("meta").permissions();
    permissions.set_readonly(false);
    std::fs::set_permissions(&stand.data_dir, permissions).expect("chmod back");
    assert!(failed.is_err(), "запись намерения должна упасть до сети");
    assert!(
        stand.gateway.writer_calls().is_empty(),
        "кадр команды не должен уйти: {:?}",
        stand.gateway.writer_calls()
    );

    let retry = controller
        .command(&ctx, "set_case", case_input("дойдёт"), Some("s1".into()))
        .await;
    let status = retry.expect("повторная команда");
    assert_eq!(status["status"], "known");
    let records = std::fs::read_to_string(stand.data_dir.join("commands.json")).expect("commands");
    assert!(
        !records.contains("не дойти"),
        "неразосланное намерение не должно попасть в журнал: {records}"
    );
}

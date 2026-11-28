use serafima_text_driver_harness::text::store::{CommandState, DirLock, Store};
use serafima_text_driver_harness::text::wire::{Mode, Mutation};
use serde_json::json;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

fn temp_dir(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("d3a-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn submit(input: &str, text: &str) -> Mutation {
    Mutation::Submit {
        conversation_id: "a".into(),
        input_id: input.into(),
        text: text.into(),
        mode: Mode::Queued,
        target_turn_id: None,
        model_ref: None,
    }
}

fn cancel(turn: &str) -> Mutation {
    Mutation::Cancel {
        conversation_id: "a".into(),
        turn_id: turn.into(),
    }
}

fn admission_receipt(input: &str, turn: &str) -> serde_json::Value {
    json!({
        "conversation_id": "a",
        "input_id": input,
        "turn_id": turn,
        "accepted_seq": 1,
        "requested_mode": "queued",
        "effective_mode": "queued",
        "target_turn_id": null,
        "result": "queued",
    })
}

fn cancel_receipt(turn: &str) -> serde_json::Value {
    json!({
        "conversation_id": "a",
        "turn_id": turn,
        "state": "queued",
        "cancel_requested": true,
    })
}

fn read_outbox_bytes(dir: &Path) -> Vec<u8> {
    std::fs::read(dir.join("text-outbox.json")).unwrap()
}

#[test]
fn append_allocates_monotonic_local_seq_and_reopens_durably() {
    let dir = temp_dir("monotonic");
    let mut store = Store::open(&dir).unwrap();
    let first = store.append("fixture_server", submit("input_1", "Привет")).unwrap();
    let second = store.append("fixture_server", submit("input_2", "Пока")).unwrap();
    assert_eq!((first.local_seq, second.local_seq), (1, 2));
    assert_ne!(first.local_id, second.local_id);
    assert_eq!(first.state, CommandState::Pending);
    assert_eq!(first.receipt, None);
    assert_eq!(first.error, None);
    drop(store);

    let store = Store::open(&dir).unwrap();
    assert_eq!(store.last_local_seq(), 2);
    assert_eq!(store.commands().len(), 2);
    assert_eq!(store.commands()[0].intent_sha256, first.intent_sha256);
    assert_eq!(store.commands()[0].state, CommandState::Pending);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn durable_write_is_atomic_0600_without_temp_leftover() {
    let dir = temp_dir("durable");
    let mut store = Store::open(&dir).unwrap();
    store.append("fixture_server", submit("input_1", "текст")).unwrap();

    let path = dir.join("text-outbox.json");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(&path).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o600);
    }
    for entry in std::fs::read_dir(&dir).unwrap().filter_map(Result::ok) {
        let name = entry.file_name();
        assert!(
            !name.to_string_lossy().starts_with('.'),
            "в каталоге остался временный файл {name:?}"
        );
    }
    let parsed: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    assert_eq!(parsed["version"], 1);
    assert_eq!(parsed["commands"][0]["state"], "pending");
    assert_eq!(parsed["commands"][0]["receipt"], serde_json::Value::Null);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn confirm_correlates_receipt_by_mutation_op() {
    let dir = temp_dir("confirm");
    let mut store = Store::open(&dir).unwrap();
    store.append("fixture_server", submit("input_1", "текст")).unwrap();
    store.append("fixture_server", cancel("turn_1")).unwrap();

    store
        .confirm("local-1", admission_receipt("input_1", "turn_1"))
        .unwrap();
    store.confirm("local-2", cancel_receipt("turn_1")).unwrap();

    assert_eq!(store.commands()[0].state, CommandState::Confirmed);
    assert_eq!(store.commands()[1].state, CommandState::Confirmed);
    assert_eq!(store.commands()[0].error, None);
    assert_eq!(store.commands()[1].receipt, Some(cancel_receipt("turn_1")));
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn foreign_receipt_is_refused_and_state_unchanged() {
    let dir = temp_dir("foreign-receipt");
    let mut store = Store::open(&dir).unwrap();
    store.append("fixture_server", submit("input_1", "текст")).unwrap();
    store.append("fixture_server", submit("input_2", "второй")).unwrap();

    let other = store
        .confirm("local-1", admission_receipt("input_9", "turn_9"))
        .unwrap_err();
    assert!(other.contains("не коррелирует"), "неожиданная ошибка: {other}");
    assert_eq!(store.commands()[0].state, CommandState::Pending);

    assert!(store.confirm("local-1", cancel_receipt("turn_x")).is_err());
    assert_eq!(store.commands()[0].state, CommandState::Pending);

    store
        .confirm("local-1", admission_receipt("input_1", "turn_1"))
        .unwrap();
    assert!(
        store
            .confirm("local-1", admission_receipt("input_1", "turn_1"))
            .is_err()
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn blocked_requires_error_and_survives_reopen() {
    let dir = temp_dir("blocked");
    let mut store = Store::open(&dir).unwrap();
    store.append("fixture_server", submit("input_1", "текст")).unwrap();
    store.block("local-1", "input_id_conflict").unwrap();
    drop(store);

    let store = Store::open(&dir).unwrap();
    assert_eq!(store.commands()[0].state, CommandState::Blocked);
    assert_eq!(store.commands()[0].error.as_deref(), Some("input_id_conflict"));
    assert_eq!(store.commands()[0].receipt, None);
    std::fs::remove_dir_all(&dir).unwrap();
}

fn prepared_outbox(dir: &Path) -> serde_json::Value {
    let mut store = Store::open(dir).unwrap();
    store.append("fixture_server", submit("input_1", "текст")).unwrap();
    store.append("fixture_server", submit("input_2", "второй")).unwrap();
    drop(store);
    serde_json::from_slice(&read_outbox_bytes(dir)).unwrap()
}

fn invalid_outbox_rejected(name: &str, mutate: impl FnOnce(&mut serde_json::Value)) {
    let dir = temp_dir(name);
    let mut value = prepared_outbox(&dir);
    mutate(&mut value);
    let tampered = serde_json::to_vec(&value).unwrap();
    std::fs::write(dir.join("text-outbox.json"), &tampered).unwrap();

    assert!(Store::open(&dir).is_err(), "ожидается отказ open");
    assert_eq!(
        read_outbox_bytes(&dir),
        tampered,
        "невалидный файл должен сохраниться как есть"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn open_refuses_tampered_hash_without_reset() {
    invalid_outbox_rejected("tampered-hash", |value| {
        value["commands"][0]["intent_sha256"] = json!("00");
    });
}

#[test]
fn open_accepts_gapped_seq_but_refuses_duplicate() {
    let dir = temp_dir("sequence-gap");
    let mut store = Store::open(&dir).unwrap();
    let _ = store.append("gw", submit("in-1", "раз")).unwrap();
    let _ = store.append("gw", submit("in-2", "два")).unwrap();
    drop(store);
    let path = dir.join("text-outbox.json");

    let mut value: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    value["commands"][0]["local_seq"] = json!(2);
    value["commands"][1]["local_seq"] = json!(5);
    value["last_local_seq"] = json!(5);
    std::fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
    let store = Store::open(&dir).unwrap();
    assert_eq!(store.commands()[1].local_seq, 5, "дыра в нумерации не отвергается");
    std::fs::remove_dir_all(&dir).unwrap();

    let dir = temp_dir("sequence-duplicate");
    let mut store = Store::open(&dir).unwrap();
    let _ = store.append("gw", submit("in-1", "раз")).unwrap();
    let _ = store.append("gw", submit("in-2", "два")).unwrap();
    drop(store);
    let path = dir.join("text-outbox.json");
    let mut value: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
    value["commands"][1]["local_seq"] = json!(1);
    std::fs::write(&path, serde_json::to_vec(&value).unwrap()).unwrap();
    assert!(Store::open(&dir).is_err(), "повтор local_seq не проходит валидацию");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn open_refuses_unknown_version() {
    invalid_outbox_rejected("unknown-version", |value| {
        value["version"] = json!(2);
    });
}

#[test]
fn open_refuses_broken_state_invariants() {
    invalid_outbox_rejected("confirmed-without-receipt", |value| {
        value["commands"][0]["state"] = json!("confirmed");
        value["commands"][0]["receipt"] = serde_json::Value::Null;
    });
    invalid_outbox_rejected("blocked-without-error", |value| {
        value["commands"][0]["state"] = json!("blocked");
        value["commands"][0]["error"] = serde_json::Value::Null;
    });
    invalid_outbox_rejected("pending-with-receipt", |value| {
        value["commands"][0]["receipt"] = json!({"conversation_id": "a"});
    });
    invalid_outbox_rejected("receipt-of-other-command", |value| {
        value["commands"][0]["state"] = json!("confirmed");
        value["commands"][0]["receipt"] = admission_receipt("input_2", "turn_9");
    });
}

#[test]
fn second_open_same_process_refused_and_lock_file_kept() {
    let dir = temp_dir("second-open");
    let store = Store::open(&dir).unwrap();
    assert!(Store::open(&dir).is_err(), "второй writer получает отказ");
    assert!(dir.join("text-client.lock").is_file());

    drop(store);
    let reopened = {
        let deadline = Instant::now() + Duration::from_secs(2);
        loop {
            match Store::open(&dir) {
                Ok(store) => break store,
                Err(_) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(20)),
                Err(e) => panic!("после drop lock освобождается: {e}"),
            }
        }
    };
    drop(reopened);
    assert!(dir.join("text-client.lock").is_file(), "lock не удаляется");
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn second_writer_process_refused_until_first_releases() {
    let dir = temp_dir("two-process");
    if let Ok(child_dir) = std::env::var("D3A_LOCK_CHILD") {
        let child_dir = PathBuf::from(child_dir);
        let _lock = DirLock::acquire(&child_dir).unwrap();
        std::fs::write(child_dir.join("child-ready"), b"1").unwrap();
        std::thread::sleep(Duration::from_secs(30));
        return;
    }

    let exe = std::env::current_exe().unwrap();
    let mut child = std::process::Command::new(&exe)
        .arg("second_writer_process_refused_until_first_releases")
        .env("D3A_LOCK_CHILD", &dir)
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn()
        .unwrap();

    let ready = dir.join("child-ready");
    let deadline = Instant::now() + Duration::from_secs(10);
    while !ready.exists() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(ready.exists(), "дочерний процесс не поднял lock за 10 секунд");

    let second = DirLock::acquire(&dir);
    assert!(second.is_err(), "второй процесс writer должен получить отказ");

    child.kill().unwrap();
    child.wait().unwrap();

    assert!(
        DirLock::acquire(&dir).is_ok(),
        "после аварии первого writer OS lock освобождается"
    );
    assert!(dir.join("text-client.lock").is_file());
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn open_with_lease_reuses_held_lease_without_reacquire() {
    let dir = temp_dir("with-lease");
    let lease = DirLock::acquire(&dir).unwrap();

    let second = match Store::open(&dir) {
        Err(e) => e,
        Ok(_) => panic!("второй open должен получить отказ занятости"),
    };
    assert!(
        second.contains("занят"),
        "второй open должен получить занятость: {second}"
    );

    let foreign = temp_dir("foreign-root");
    let other = DirLock::acquire(&foreign).unwrap();
    let wrong_root = match Store::open_with_lease(&dir, &other) {
        Err(e) => e,
        Ok(_) => panic!("lease чужого root должен быть отвергнут"),
    };
    assert!(
        wrong_root.contains("другого root"),
        "lease чужого root должен быть отвергнут: {wrong_root}"
    );

    let mut store = Store::open_with_lease(&dir, &lease).unwrap();
    store.append("srv", submit("input-lease", "текст")).unwrap();
    assert_eq!(
        Store::read_snapshot(&dir).unwrap().len(),
        1,
        "запись под lease сохранена"
    );

    drop(store);
    drop(lease);
    assert!(dir.join("text-client.lock").is_file(), "lock не удаляется");
    std::fs::remove_dir_all(&dir).unwrap();
    std::fs::remove_dir_all(&foreign).unwrap();
}

fn terminal_entry(input: &str, turn: &str) -> serafima_text_driver_harness::text::wire::EntryView {
    use serafima_text_driver_harness::text::wire::{EntryView, TurnState};
    EntryView {
        conversation_id: "a".into(),
        turn_id: turn.into(),
        accepted_seq: 1,
        state: TurnState::Answered,
        source_id: input.into(),
        raw: json!({}),
    }
}

#[test]
fn discard_then_reopen_keeps_valid_outbox() {
    let dir = temp_dir("discard-reopen");
    let mut store = Store::open(&dir).unwrap();
    let first = store.append("gw", submit("in-1", "раз")).unwrap();
    let second = store.append("gw", submit("in-2", "два")).unwrap();
    store.discard(&first.local_id).unwrap();
    drop(store);

    let store = Store::open(&dir).unwrap();
    let commands = store.commands();
    assert_eq!(commands.len(), 1, "outbox после discard-reopen");
    assert_eq!(commands[0].local_id, second.local_id);
    assert_eq!(commands[0].local_seq, 2, "local_seq переживает удаление");
    assert_eq!(store.last_local_seq(), 2);
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn full_lifecycle_reopen_keeps_valid_outbox() {
    let dir = temp_dir("lifecycle-reopen");
    let mut store = Store::open(&dir).unwrap();
    let command = store.append("gw", submit("in-1", "раз")).unwrap();
    store
        .confirm(&command.local_id, admission_receipt("in-1", "t-1"))
        .unwrap();
    store
        .remove_terminal(&command.local_id, &terminal_entry("in-1", "t-1"))
        .unwrap();
    drop(store);

    let mut store = Store::open(&dir).unwrap();
    assert!(
        store.commands().is_empty(),
        "после полного жизненного цикла outbox пуст"
    );
    assert_eq!(store.last_local_seq(), 1, "последний выданный seq сохранён");
    let next = store.append("gw", submit("in-2", "два")).unwrap();
    assert_eq!(
        next.local_seq, 2,
        "новая строка продолжает нумерацию без переиспользования"
    );
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn gap_file_after_discards_stays_valid() {
    let dir = temp_dir("gap-file");
    let mut store = Store::open(&dir).unwrap();
    let first = store.append("gw", submit("in-1", "раз")).unwrap();
    let second = store.append("gw", submit("in-2", "два")).unwrap();
    let third = store.append("gw", submit("in-3", "три")).unwrap();
    store.discard(&first.local_id).unwrap();
    store.discard(&second.local_id).unwrap();
    drop(store);

    let mut store = Store::open(&dir).unwrap();
    assert_eq!(store.commands().len(), 1, "gap-файл остаётся валидным");
    assert_eq!(store.commands()[0].local_seq, 3);
    let next = store.append("gw", submit("in-4", "четыре")).unwrap();
    assert_eq!(next.local_seq, 4, "нумерация продолжается за gap");
    assert_eq!(next.local_id, third.local_id.replace("local-3", "local-4"));
    std::fs::remove_dir_all(&dir).unwrap();
}

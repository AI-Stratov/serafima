use std::path::{Path, PathBuf};
use std::time::Duration;

use serafima_text_driver_harness::test_support::{Control, Event as GwEvent, Gateway};
use serafima_text_driver_harness::text::config::TextConfig;
use serafima_text_driver_harness::text::driver::{
    Command, DriverCore, DriverHooks, Event, Read, ReadResult, TERMINAL_POLL, run,
};
use serafima_text_driver_harness::text::store::{CommandState, Store};
use serafima_text_driver_harness::text::wire::{Mode, Mutation};
use tokio::sync::{broadcast, mpsc, oneshot};

const WAIT: Duration = Duration::from_secs(8);
const SHORT: Duration = Duration::from_millis(700);

struct Driver {
    commands: mpsc::Sender<Command>,
    events: broadcast::Receiver<Event>,
    shutdown: oneshot::Sender<()>,
}

fn tmp_root(name: &str) -> PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .subsec_nanos();
    std::env::temp_dir().join(format!("d3b-{}-{name}-{nanos}", std::process::id()))
}

fn start_driver(config: &TextConfig, hooks: DriverHooks) -> Driver {
    let store = Store::open(&config.data_dir).expect("store");
    let (core, commands, command_rx, events) = DriverCore::new(config.clone(), store, hooks);
    let (shutdown, shutdown_rx) = oneshot::channel();
    tokio::spawn(run(core, command_rx, shutdown_rx));
    Driver {
        commands,
        events,
        shutdown,
    }
}

async fn wait_event(
    events: &mut broadcast::Receiver<Event>,
    timeout: Duration,
    pred: impl Fn(&Event) -> bool,
) -> Option<Event> {
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        let left = deadline.saturating_duration_since(tokio::time::Instant::now());
        match tokio::time::timeout(left, events.recv()).await {
            Err(_) => return None,
            Ok(Err(tokio::sync::broadcast::error::RecvError::Lagged(_))) => continue,
            Ok(Err(_)) => return None,
            Ok(Ok(event)) => {
                if pred(&event) {
                    return Some(event);
                }
            }
        }
    }
}

async fn submit(driver: &Driver, conversation: &str, text: &str) -> String {
    let (tx, rx) = oneshot::channel();
    driver
        .commands
        .send(Command::Submit {
            conversation_id: conversation.into(),
            text: text.into(),
            mode: Mode::Queued,
            target_turn_id: None,
            reply: tx,
        })
        .await
        .expect("driver жив");
    rx.await.expect("reply").expect("local_id")
}

async fn cancel(driver: &Driver, conversation: &str, turn_id: &str) -> String {
    let (tx, rx) = oneshot::channel();
    driver
        .commands
        .send(Command::Cancel {
            conversation_id: conversation.into(),
            turn_id: turn_id.into(),
            reply: tx,
        })
        .await
        .expect("driver жив");
    rx.await.expect("reply").expect("local_id")
}

async fn send_read(
    driver: &Driver,
    conversation: &str,
    turn_id: &str,
) -> oneshot::Receiver<Result<ReadResult, String>> {
    let (tx, rx) = oneshot::channel();
    driver
        .commands
        .send(Command::Read {
            read: Read::Get {
                conversation_id: conversation.into(),
                turn_id: turn_id.into(),
            },
            reply: tx,
        })
        .await
        .expect("driver жив");
    rx
}

async fn retry(driver: &Driver, local_id: &str) {
    let (tx, rx) = oneshot::channel();
    driver
        .commands
        .send(Command::Retry {
            local_id: local_id.into(),
            reply: tx,
        })
        .await
        .expect("driver жив");
    rx.await.expect("reply").expect("retry");
}

async fn discard(driver: &Driver, local_id: &str) {
    let (tx, rx) = oneshot::channel();
    driver
        .commands
        .send(Command::Discard {
            local_id: local_id.into(),
            reply: tx,
        })
        .await
        .expect("driver жив");
    rx.await.expect("reply").expect("discard");
}

fn snapshot(data_dir: &Path) -> Vec<serafima_text_driver_harness::text::store::Command> {
    Store::read_snapshot(data_dir).expect("snapshot")
}

fn input_id_of(command: &serafima_text_driver_harness::text::store::Command) -> &str {
    match &command.mutation {
        Mutation::Submit { input_id, .. } => input_id,
        _ => panic!("ожидается submit"),
    }
}

struct Fixture {
    gateway: Gateway,
    data_dir: PathBuf,
    root: PathBuf,
}

fn setup(name: &str) -> Fixture {
    let root = tmp_root(name);
    let gateway = Gateway::spawn(&root.join("state"), &root.join("data"));
    let data_dir = gateway.config.data_dir.clone();
    Fixture {
        gateway,
        data_dir,
        root,
    }
}

async fn apply(gateway: &mut Gateway, control: Control, name: &str) {
    gateway.send(control);
    gateway.wait_control(name, WAIT).await;
}

async fn drain(gateway: &mut Gateway) {
    while gateway.next_event(Duration::from_millis(150)).await.is_some() {}
}

async fn confirmed_event(driver: &mut Driver, local_id: &str) -> bool {
    wait_event(
        &mut driver.events,
        WAIT,
        |event| matches!(event, Event::Confirmed { local_id: id, .. } if id == local_id),
    )
    .await
    .is_some()
}

#[tokio::test]
async fn cancel_lane_works_while_submit_held() {
    let mut fx = setup("cancel-lane");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "первый").await;
    assert!(confirmed_event(&mut driver, &a1).await, "a1 подтверждён");
    drain(&mut fx.gateway).await;

    apply(&mut fx.gateway, Control::HoldSubmits, "hold_submits").await;
    let a2 = submit(&driver, "conv-1", "второй").await;
    fx.gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "submit"),
        )
        .await
        .expect("a2 дошёл до gateway");
    assert!(
        wait_event(&mut driver.events, SHORT, |event| matches!(
            event,
            Event::Confirmed { .. }
        ))
        .await
        .is_none(),
        "held submit не подтверждается"
    );

    let c1 = cancel(&driver, "conv-1", "t-1").await;
    fx.gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "cancel"),
        )
        .await
        .expect("cancel прошёл отдельную lane при held submit");
    assert!(confirmed_event(&mut driver, &c1).await, "cancel подтверждён");

    apply(&mut fx.gateway, Control::ReleaseHolds, "release_holds").await;
    assert!(confirmed_event(&mut driver, &a2).await, "a2 подтверждён после release");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn reads_do_not_wait_for_submit_and_queue_per_conversation() {
    let mut fx = setup("reads-lane");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "первый").await;
    assert!(confirmed_event(&mut driver, &a1).await);

    apply(&mut fx.gateway, Control::HoldSubmits, "hold_submits").await;
    let _a2 = submit(&driver, "conv-1", "второй").await;

    let first = send_read(&driver, "conv-1", "t-1").await;
    let first = tokio::time::timeout(WAIT, first)
        .await
        .expect("первый read завершился")
        .expect("ответ получен")
        .expect("ok");
    assert_eq!(first.entries[0].turn_id, "t-1");
    let second = send_read(&driver, "conv-1", "t-1").await;
    let second = tokio::time::timeout(WAIT, second)
        .await
        .expect("второй read завершился")
        .expect("ответ получен")
        .expect("ok");
    assert_eq!(second.entries[0].state.as_str(), "queued");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn in_flight_limit_is_not_exceeded() {
    let mut fx = setup("inflight");
    let driver = start_driver(&fx.gateway.config, DriverHooks::default());
    apply(&mut fx.gateway, Control::HoldReads, "hold_reads").await;

    let mut replies = Vec::new();
    for i in 1..=9 {
        replies.push(send_read(&driver, &format!("conv-{i}"), "t-1").await);
    }
    tokio::time::sleep(Duration::from_millis(500)).await;

    let mut requests = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { op, .. } if op == "get") {
            requests += 1;
        }
    }
    assert_eq!(requests, 8, "ровно MAX_IN_FLIGHT get ушло, 9-й остался в очереди");

    apply(&mut fx.gateway, Control::ReleaseHolds, "release_holds").await;
    for reply in replies {
        let _ = tokio::time::timeout(WAIT, reply).await.expect("все reads завершились");
    }
    let mut total = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { op, .. } if op == "get") {
            total += 1;
        }
    }
    assert!(total >= 1, "после release 9-й read ушёл в gateway");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn replay_after_disconnect_repeats_exact_mutation_with_new_request_id() {
    let mut fx = setup("replay");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    apply(&mut fx.gateway, Control::HoldSubmits, "hold_submits").await;

    let a1 = submit(&driver, "conv-1", "запомни меня").await;
    let first = fx
        .gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "submit"),
        )
        .await
        .expect("первая отправка");
    let GwEvent::Request {
        request_id: first_id,
        payload: first_payload,
        ..
    } = first
    else {
        unreachable!()
    };

    apply(&mut fx.gateway, Control::DropAll, "drop_all").await;
    let second = fx
        .gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "submit"),
        )
        .await
        .expect("replay после reconnect");
    let GwEvent::Request {
        request_id: second_id,
        payload: second_payload,
        ..
    } = second
    else {
        unreachable!()
    };

    assert_ne!(first_id, second_id, "replay несёт новый request_id");
    let strip = |payload: &serde_json::Value| {
        let mut cleaned = payload.clone();
        cleaned.as_object_mut().unwrap().remove("request_id");
        cleaned
    };
    assert_eq!(
        strip(&first_payload),
        strip(&second_payload),
        "payload повторён точно, кроме request_id"
    );

    apply(&mut fx.gateway, Control::ReleaseHolds, "release_holds").await;
    assert!(confirmed_event(&mut driver, &a1).await, "a1 подтверждён после replay");
    let rows = snapshot(&fx.data_dir);
    assert_eq!(rows.len(), 1, "одна строка в outbox, дубликат-ACK не создал запись");
    assert_eq!(
        rows[0].state,
        CommandState::Confirmed,
        "строка подтверждена, не blocked"
    );
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn transient_error_keeps_row_and_no_auto_retry_until_reconnect() {
    let mut fx = setup("transient");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    apply(
        &mut fx.gateway,
        Control::FailNextSubmit {
            code: "unavailable".into(),
        },
        "fail_next_submit",
    )
    .await;

    let a1 = submit(&driver, "conv-1", "повторюсь").await;
    wait_event(
        &mut driver.events,
        WAIT,
        |event| matches!(event, Event::TransientError { local_id, .. } if local_id == &a1),
    )
    .await
    .expect("transient событие");
    drain(&mut fx.gateway).await;

    let rows = snapshot(&fx.data_dir);
    assert_eq!(rows[0].state, CommandState::Pending, "строка осталась pending");
    assert_eq!(input_id_of(&rows[0]), "in-1");

    tokio::time::sleep(Duration::from_millis(700)).await;
    let mut submits = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { op, .. } if op == "submit") {
            submits += 1;
        }
    }
    assert_eq!(submits, 0, "без автоповтора в том же соединении");

    apply(&mut fx.gateway, Control::DropAll, "drop_all").await;
    let replay = fx
        .gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "submit"),
        )
        .await
        .expect("replay после reconnect");
    let GwEvent::Request { input_id, payload, .. } = replay else {
        unreachable!()
    };
    assert_eq!(input_id.as_deref(), Some("in-1"), "replay тем же input_id");
    assert_eq!(payload["text"], "повторюсь", "replay тем же payload");
    assert!(confirmed_event(&mut driver, &a1).await, "подтверждён после retry");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn permanent_error_blocks_scope_but_cancel_lane_stays_alive() {
    let mut fx = setup("blocked");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a0 = submit(&driver, "conv-1", "ок").await;
    assert!(confirmed_event(&mut driver, &a0).await);
    drain(&mut fx.gateway).await;

    apply(
        &mut fx.gateway,
        Control::FailNextSubmit { code: "failed".into() },
        "fail_next_submit",
    )
    .await;
    let a1 = submit(&driver, "conv-1", "плохая").await;
    wait_event(
        &mut driver.events,
        WAIT,
        |event| matches!(event, Event::Blocked { local_id, .. } if local_id == &a1),
    )
    .await
    .expect("blocked событие");
    drain(&mut fx.gateway).await;
    let rows = snapshot(&fx.data_dir);
    let blocked = rows.iter().find(|command| command.local_id == a1).expect("строка");
    assert_eq!(blocked.state, CommandState::Blocked, "строка blocked в outbox");
    assert!(
        blocked.error.as_deref().unwrap_or_default().contains("failed"),
        "ошибка сохранена"
    );

    let _a2 = submit(&driver, "conv-1", "очередная").await;
    tokio::time::sleep(Duration::from_millis(500)).await;
    let mut submits = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { op, .. } if op == "submit") {
            submits += 1;
        }
    }
    assert_eq!(submits, 0, "новый submit scope не уходит при blocked в голове FIFO");

    let c1 = cancel(&driver, "conv-1", "t-1").await;
    fx.gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "cancel"),
        )
        .await
        .expect("cancel lane жив при blocked submit");
    assert!(confirmed_event(&mut driver, &c1).await, "cancel подтверждён");
    drain(&mut fx.gateway).await;

    retry(&driver, &a1).await;
    let replay = fx
        .gateway
        .wait_request(
            WAIT,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "submit"),
        )
        .await
        .expect("retry отправляет строку");
    let GwEvent::Request { input_id, .. } = replay else {
        unreachable!()
    };
    assert_eq!(
        input_id.as_deref(),
        Some(input_id_of(blocked)),
        "retry повторяет ту же mutation"
    );
    assert!(
        confirmed_event(&mut driver, &a1).await,
        "после retry строка подтверждена"
    );
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn blocked_discard_removes_row_without_resend() {
    let mut fx = setup("discard");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    apply(
        &mut fx.gateway,
        Control::FailNextSubmit { code: "failed".into() },
        "fail_next_submit",
    )
    .await;
    let a1 = submit(&driver, "conv-1", "отменю").await;
    wait_event(&mut driver.events, WAIT, |event| matches!(event, Event::Blocked { .. }))
        .await
        .expect("blocked");
    drain(&mut fx.gateway).await;

    discard(&driver, &a1).await;
    assert!(snapshot(&fx.data_dir).is_empty(), "discard удаляет строку из outbox");

    let a2 = submit(&driver, "conv-1", "следом").await;
    assert!(
        confirmed_event(&mut driver, &a2).await,
        "новый submit уходит после discard"
    );
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn server_id_mismatch_rejects_and_keeps_outbox_pending() {
    let mut fx = setup("server-id");
    apply(
        &mut fx.gateway,
        Control::HelloServerId {
            server_id: Some("чужой-gateway".into()),
        },
        "hello_server_id",
    )
    .await;
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "не уйдёт").await;

    wait_event(&mut driver.events, WAIT, |event| {
        matches!(event, Event::HelloRejected { .. })
    })
    .await
    .expect("hello отклонён по server_id");
    tokio::time::sleep(Duration::from_millis(500)).await;
    let mut requests = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { .. }) {
            requests += 1;
        }
    }
    assert_eq!(requests, 0, "outbox не отправляется при mismatch server_id");
    assert_eq!(
        snapshot(&fx.data_dir)[0].state,
        CommandState::Pending,
        "строка осталась pending"
    );

    apply(
        &mut fx.gateway,
        Control::HelloServerId { server_id: None },
        "hello_server_id",
    )
    .await;
    assert!(
        confirmed_event(&mut driver, &a1).await,
        "после починки hello строка уходит"
    );
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn missing_subprotocol_rejects_connection() {
    let mut fx = setup("subprotocol");
    apply(&mut fx.gateway, Control::DropSubprotocol, "drop_subprotocol").await;
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let _ = submit(&driver, "conv-1", "текст").await;

    wait_event(&mut driver.events, WAIT, |event| {
        matches!(event, Event::HelloRejected { .. })
    })
    .await
    .expect("соединение отклонено без подпротокола");
    tokio::time::sleep(Duration::from_millis(500)).await;
    let mut requests = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { .. }) {
            requests += 1;
        }
    }
    assert_eq!(requests, 0, "без подпротокола outbox не отправляется");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn wrong_pin_never_connects() {
    let mut fx = setup("pin");
    let mut config = fx.gateway.config.clone();
    config.fingerprint =
        "00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF".into();
    let driver = start_driver(&config, DriverHooks::default());
    let _ = submit(&driver, "conv-1", "текст").await;

    tokio::time::sleep(Duration::from_millis(800)).await;
    let mut requests = 0usize;
    while let Some(event) = fx.gateway.next_event(SHORT).await {
        if matches!(event, GwEvent::Request { .. }) {
            requests += 1;
        }
    }
    assert_eq!(requests, 0, "чужой отпечаток не соединяется и не отправляет outbox");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn terminal_read_confirms_and_deletes_row() {
    let mut fx = setup("terminal");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "долгая").await;
    assert!(confirmed_event(&mut driver, &a1).await);

    apply(
        &mut fx.gateway,
        Control::SetTurnState {
            turn_id: "t-1".into(),
            state: "answered".into(),
        },
        "set_turn_state",
    )
    .await;
    let deleted = wait_event(
        &mut driver.events,
        TERMINAL_POLL * 3,
        |event| matches!(event, Event::Deleted { local_id } if local_id == &a1),
    )
    .await;
    assert!(deleted.is_some(), "terminal read удаляет строку: {deleted:?}");

    assert!(snapshot(&fx.data_dir).is_empty(), "outbox пуст после terminal");
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn shutdown_stops_task_without_leaks() {
    let fx = setup("shutdown");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "финиш").await;
    assert!(confirmed_event(&mut driver, &a1).await);
    let _ = driver.shutdown.send(());
    wait_event(&mut driver.events, WAIT, |event| matches!(event, Event::Stopped))
        .await
        .expect("Stopped событие при shutdown");
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

#[tokio::test]
async fn terminal_read_survives_disconnect_and_requeues() {
    let mut fx = setup("terminal-drop");
    let mut driver = start_driver(&fx.gateway.config, DriverHooks::default());
    let a1 = submit(&driver, "conv-1", "долгая").await;
    assert!(confirmed_event(&mut driver, &a1).await);

    apply(
        &mut fx.gateway,
        Control::SetTurnState {
            turn_id: "t-1".into(),
            state: "answered".into(),
        },
        "set_turn_state",
    )
    .await;
    apply(&mut fx.gateway, Control::HoldReads, "hold_reads").await;
    let held_get = fx
        .gateway
        .wait_request(
            TERMINAL_POLL * 3,
            |event| matches!(event, GwEvent::Request { op, .. } if op == "get"),
        )
        .await;
    assert!(held_get.is_some(), "terminal get ушёл и держится in-flight");

    apply(&mut fx.gateway, Control::DropAll, "drop_all").await;
    let dropped = wait_event(&mut driver.events, WAIT, |event| {
        matches!(event, Event::Disconnected { .. })
    })
    .await;
    assert!(dropped.is_some(), "обрыв при in-flight get увиден: {dropped:?}");

    apply(&mut fx.gateway, Control::ReleaseHolds, "release_holds").await;
    let deleted = wait_event(
        &mut driver.events,
        WAIT,
        |event| matches!(event, Event::Deleted { local_id } if local_id == &a1),
    )
    .await;
    assert!(
        deleted.is_some(),
        "после reconnect строка дочитывается и удаляется: {deleted:?}"
    );
    assert!(
        snapshot(&fx.data_dir).is_empty(),
        "outbox пуст после reconnect-дочитывания"
    );
    let _ = driver.shutdown.send(());
    fx.gateway.shutdown().await;
    let _ = std::fs::remove_dir_all(&fx.root);
}

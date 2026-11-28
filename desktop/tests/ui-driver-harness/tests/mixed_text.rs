use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use serafima_ui_driver_harness::text::config::TextConfig;
use serafima_ui_driver_harness::text::driver::{DriverCore, DriverHooks, Event, Read, run};
use serafima_ui_driver_harness::text::facade::Facade;
use serafima_ui_driver_harness::text::store::Store;
use serafima_ui_driver_harness::text::transport_ui as text_ui;
use serafima_ui_driver_harness::text::wire::{Mode, TurnState};
use serafima_ui_driver_harness::ui::transport::{ActorCommand, spawn as spawn_actor};
use serafima_ui_driver_harness::ui_text_gateway::{
    CONVERSATION_A, CONVERSATION_B, Control, Event as GatewayEvent, TEXT_SERVER_ID, UiTextGateway,
};
use serde_json::json;
use tokio::sync::{mpsc, oneshot};

const TIMEOUT: Duration = Duration::from_secs(10);
const RECONNECT: Duration = Duration::from_secs(6);

struct Stand {
    gateway: UiTextGateway,
    facade: Facade,
    events: tokio::sync::broadcast::Receiver<Event>,
    commands: mpsc::Sender<ActorCommand>,
    _shutdown: oneshot::Sender<()>,
    run_handle: tokio::task::JoinHandle<()>,
}

impl Stand {
    async fn spawn(tag: &str) -> Stand {
        Self::spawn_with_hooks(tag, DriverHooks::default()).await
    }

    async fn spawn_with_hooks(tag: &str, hooks: DriverHooks) -> Stand {
        let base = std::env::temp_dir().join(format!(
            "ui7-mixed-{tag}-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let gateway = UiTextGateway::spawn(&base.join("state"), &base.join("data"));
        let actor = spawn_actor(gateway.config.clone());
        let commands = actor.commands.clone();
        let text_config = TextConfig {
            protocol: serafima_ui_driver_harness::text::wire::TextProtocol::V1,
            server_id: TEXT_SERVER_ID.into(),
            url: String::new(),
            fingerprint: String::new(),
            token_file: gateway.config.token_file.clone(),
            data_dir: base.join("data"),
        };
        let store = Store::open(&base.join("data")).expect("store open");
        let transport = text_ui::spawn_ui(text_config.clone(), actor);
        let (core, command_tx, command_rx, events) = DriverCore::with_transport(text_config, store, hooks, transport);
        let (shutdown_tx, shutdown_rx) = oneshot::channel();
        let run_handle = tokio::spawn(run(core, command_rx, shutdown_rx));
        let mut stand = Stand {
            gateway,
            facade: Facade::new(command_tx),
            events,
            commands,
            _shutdown: shutdown_tx,
            run_handle,
        };
        stand.wait_driver_event(|event| matches!(event, Event::Connected)).await;
        stand
    }

    async fn wait_driver_event(&mut self, pred: impl Fn(&Event) -> bool) -> Event {
        let deadline = tokio::time::Instant::now() + TIMEOUT;
        loop {
            if self.run_handle.is_finished() {
                let error = (&mut self.run_handle).await.err();
                panic!("run драйвера завершился: {error:?}");
            }
            let left = deadline.saturating_duration_since(tokio::time::Instant::now());
            match tokio::time::timeout(left, self.events.recv()).await {
                Ok(Ok(event)) if pred(&event) => return event,
                Ok(Ok(_)) | Ok(Err(tokio::sync::broadcast::error::RecvError::Lagged(_))) => continue,
                Ok(Err(_)) | Err(_) => panic!("событие драйвера не пришло"),
            }
        }
    }

    async fn wait_gateway_event(&mut self, pred: impl Fn(&GatewayEvent) -> bool) -> GatewayEvent {
        self.gateway.wait_event(TIMEOUT, pred).await
    }

    async fn wait_gateway_event_for(
        &mut self,
        timeout: Duration,
        pred: impl Fn(&GatewayEvent) -> bool,
    ) -> GatewayEvent {
        self.gateway.wait_event(timeout, pred).await
    }

    async fn control(&mut self, control: Control, name: &str) {
        self.gateway.send(control);
        self.gateway.wait_control(name, TIMEOUT).await;
    }

    fn receipt_turn_id(&self, commands: &[serafima_ui_driver_harness::text::store::Command], local_id: &str) -> String {
        commands
            .iter()
            .find(|command| command.local_id == local_id)
            .and_then(|command| command.receipt.as_ref())
            .and_then(|receipt| receipt["turn_id"].as_str())
            .expect("turn_id в receipt")
            .to_string()
    }

    async fn catalog_query(
        &self,
        group: &str,
    ) -> oneshot::Receiver<Result<serde_json::Value, serafima_ui_driver_harness::ui::UiError>> {
        let (respond, reply) = oneshot::channel();
        self.commands
            .send(ActorCommand::Rpc {
                group: group.into(),
                op: "catalog.query".into(),
                input: json!({}),
                respond,
                sent: None,
            })
            .await
            .expect("actor жив");
        reply
    }

    async fn shutdown(self) {
        self.gateway.shutdown().await;
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn mixed_catalog_and_text_share_eight_inflight() {
    let mut stand = Stand::spawn("eight-inflight").await;

    stand.control(Control::HoldResponses, "hold_responses").await;

    let submit = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a1.".into(), Mode::Queued, None);
    let mut catalog = Vec::new();
    for i in 0..7 {
        catalog.push(stand.catalog_query(&format!("g{i}")).await);
    }
    let _ = submit.await.expect("submit принят драйвером");

    for _ in 0..8 {
        stand
            .wait_gateway_event(|event| matches!(event, GatewayEvent::Rpc { .. }))
            .await;
    }

    tokio::time::sleep(Duration::from_millis(300)).await;
    assert_eq!(stand.gateway.peak(), 8, "фактическая одновременность должна быть 8");

    stand.control(Control::ReleaseHolds, "release_holds").await;
    for reply in catalog {
        reply.await.expect("actor ответил").expect("catalog ok");
    }
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn written_means_real_wire() {
    let sent_fired = Arc::new(AtomicBool::new(false));
    let flag = Arc::clone(&sent_fired);
    let hooks = DriverHooks {
        on_sent: Some(Arc::new(move |_| {
            flag.store(true, Ordering::SeqCst);
            false
        })),
        ..DriverHooks::default()
    };
    let mut stand = Stand::spawn_with_hooks("written-real", hooks).await;

    stand.control(Control::HoldResponses, "hold_responses").await;
    let mut catalog = Vec::new();
    for i in 0..8 {
        catalog.push(stand.catalog_query(&format!("g{i}")).await);
    }
    for _ in 0..8 {
        stand
            .wait_gateway_event(|event| matches!(event, GatewayEvent::Rpc { .. }))
            .await;
    }
    tokio::time::sleep(Duration::from_millis(300)).await;

    let _local_id = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача w1.".into(), Mode::Queued, None)
        .await
        .expect("submit принят драйвером");
    tokio::time::sleep(Duration::from_millis(300)).await;
    assert!(
        !sent_fired.load(Ordering::SeqCst),
        "Written прошёл до реальной записи кадра в websocket"
    );

    stand.control(Control::ReleaseHolds, "release_holds").await;
    for reply in catalog {
        reply.await.expect("actor ответил").expect("catalog ok");
    }
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn lost_ack_retransmits_without_turn_duplication() {
    let mut stand = Stand::spawn("lost-ack").await;

    stand.control(Control::HoldResponses, "hold_responses").await;
    let local_id = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a2.".into(), Mode::Queued, None)
        .await
        .expect("submit");
    let first = stand
        .wait_gateway_event(|event| matches!(event, GatewayEvent::TextRequest { .. }))
        .await;
    let input_id = match &first {
        GatewayEvent::TextRequest { input_id, .. } => input_id.clone().expect("input_id"),
        _ => unreachable!(),
    };

    stand.control(Control::DropAll, "drop_all").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Disconnected { .. }))
        .await;
    stand.wait_driver_event(|event| matches!(event, Event::Connected)).await;
    stand
        .wait_gateway_event_for(
            RECONNECT,
            |event| matches!(event, GatewayEvent::TextRequest { input_id: Some(id), .. } if *id == input_id),
        )
        .await;

    stand.control(Control::ReleaseHolds, "release_holds").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    let snapshot = stand.facade.snapshot(None).await.expect("snapshot");
    let confirmed: Vec<_> = snapshot.commands.iter().filter(|c| c.local_id == local_id).collect();
    assert_eq!(confirmed.len(), 1);
    assert!(confirmed[0].receipt.is_some(), "подтверждённый receipt сохранён");

    let history = stand
        .facade
        .read(Read::History {
            conversation_id: CONVERSATION_A.into(),
            before_seq: None,
            limit: 10,
        })
        .await
        .expect("history");
    let turns = history
        .entries
        .iter()
        .filter(|entry| entry.source_id == input_id)
        .count();
    assert_eq!(turns, 1, "retransmit не должен создавать второй turn");
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn cancel_independent_b_while_a_ack_held() {
    let mut stand = Stand::spawn("cancel-b").await;

    let local_b = stand
        .facade
        .submit(CONVERSATION_B.into(), "Задача b1.".into(), Mode::Queued, None)
        .await
        .expect("submit b");
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    let snapshot = stand.facade.snapshot(None).await.expect("snapshot");
    let turn_b = stand.receipt_turn_id(&snapshot.commands, &local_b);
    stand
        .control(
            Control::SetTurnState {
                turn_id: turn_b.clone(),
                state: "running".into(),
                reply: None,
            },
            "set_turn_state",
        )
        .await;

    stand.control(Control::HoldResponses, "hold_responses").await;
    let submit_a = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a3.".into(), Mode::Queued, None);
    let _ = submit_a.await.expect("submit a принят");
    stand
        .wait_gateway_event(|e| matches!(e, GatewayEvent::TextRequest { op, .. } if op == "submit"))
        .await;
    let cancel_b = stand.facade.cancel(CONVERSATION_B.into(), turn_b.clone());
    let _ = cancel_b.await.expect("cancel b принят");
    let cancel_before_release = {
        let deadline = tokio::time::Instant::now() + Duration::from_millis(1500);
        loop {
            let left = deadline.saturating_duration_since(tokio::time::Instant::now());
            match stand.gateway.next_event(left).await {
                Some(GatewayEvent::TextRequest { op, .. }) if op == "cancel" => break true,
                Some(_) => continue,
                None => break false,
            }
        }
    };

    stand.control(Control::ReleaseHolds, "release_holds").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    let read_b = stand
        .facade
        .read(Read::Get {
            conversation_id: CONVERSATION_B.into(),
            turn_id: turn_b,
        })
        .await
        .expect("get b");
    assert_eq!(read_b.entries[0].state, TurnState::Interrupted);
    let snapshot = stand.facade.snapshot(None).await.expect("snapshot");
    assert!(
        snapshot.commands.iter().any(|command| command.receipt.is_some()),
        "a и b имеют подтверждённые receipts"
    );
    stand.shutdown().await;
    assert!(
        cancel_before_release,
        "cancel did not reach wire until held submit ACK was released"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn wrong_text_hello_server_id_rejects_connection() {
    let mut stand = Stand::spawn("wrong-hello").await;

    stand
        .control(
            Control::TextHelloServerId(Some("gw-chuzhoi".into())),
            "text_hello_server_id",
        )
        .await;
    stand.control(Control::DropAll, "drop_all").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::HelloRejected { .. }))
        .await;

    let _ = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a4.".into(), Mode::Queued, None)
        .await
        .expect("submit локален");

    stand
        .control(
            Control::TextHelloServerId(Some(TEXT_SERVER_ID.into())),
            "text_hello_server_id",
        )
        .await;
    stand.control(Control::DropAll, "drop_all").await;
    stand.wait_driver_event(|event| matches!(event, Event::Connected)).await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn server_text_op_rejection_settles_without_retransmit() {
    let mut stand = Stand::spawn("reject-op").await;

    stand
        .control(
            Control::RejectNextTextOp {
                code: "not_found".into(),
            },
            "reject_next_text_op",
        )
        .await;
    let local_id = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a1.".into(), Mode::Queued, None)
        .await
        .expect("submit");
    stand
        .wait_gateway_event(|event| matches!(event, GatewayEvent::TextRequest { .. }))
        .await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Blocked { .. }))
        .await;

    let repeated = stand.gateway.next_event(Duration::from_secs(2)).await;
    assert!(
        !matches!(&repeated, Some(GatewayEvent::TextRequest { .. })),
        "после персистентного отказа шлёт повторный кадр: {repeated:?}"
    );
    let snapshot = stand.facade.snapshot(None).await.expect("snapshot");
    let command = snapshot
        .commands
        .iter()
        .find(|command| command.local_id == local_id)
        .expect("строка в outbox");
    assert_eq!(
        command.state,
        serafima_ui_driver_harness::text::store::CommandState::Blocked
    );
    assert!(
        command.error.as_deref().unwrap_or_default().contains("not_found"),
        "код отказа сохранён: {:?}",
        command.error
    );
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn late_answer_a_does_not_touch_b() {
    let mut stand = Stand::spawn("late-a").await;

    stand.control(Control::HoldResponses, "hold_responses").await;
    let _local_a = stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a1.".into(), Mode::Queued, None)
        .await
        .expect("submit a");
    stand
        .wait_gateway_event(|event| matches!(event, GatewayEvent::TextRequest { .. }))
        .await;

    stand.control(Control::ReleaseHolds, "release_holds").await;
    let confirmed = stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;
    let turn_a = match &confirmed {
        Event::Confirmed { receipt, .. } => receipt["turn_id"].as_str().expect("turn a").to_string(),
        _ => unreachable!(),
    };

    let local_b = stand
        .facade
        .submit(CONVERSATION_B.into(), "Задача b1.".into(), Mode::Queued, None)
        .await
        .expect("submit b");
    let confirmed_b = stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { local_id, .. } if local_id == &local_b))
        .await;
    let turn_b = match &confirmed_b {
        Event::Confirmed { receipt, .. } => receipt["turn_id"].as_str().expect("turn b").to_string(),
        _ => unreachable!(),
    };
    assert_ne!(turn_a, turn_b);
    let snapshot = stand.facade.snapshot(None).await.expect("snapshot");
    let turn_b_stored = stand.receipt_turn_id(&snapshot.commands, &local_b);
    assert_eq!(turn_b_stored, turn_b, "receipt b сохранён поздним a не изменён");
    stand.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn fault_control_broken_dedup_creates_second_turn() {
    let broken = std::env::var("UI7_BREAK_DEDUP").is_ok();
    let mut stand = Stand::spawn("fault-dedup").await;

    stand.control(Control::HoldResponses, "hold_responses").await;
    stand
        .facade
        .submit(CONVERSATION_A.into(), "Задача a1.".into(), Mode::Queued, None)
        .await
        .expect("submit");
    let first = stand
        .wait_gateway_event(|event| matches!(event, GatewayEvent::TextRequest { .. }))
        .await;
    let input_id = match &first {
        GatewayEvent::TextRequest { input_id, .. } => input_id.clone().expect("input_id"),
        _ => unreachable!(),
    };
    stand.control(Control::DropAll, "drop_all").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Disconnected { .. }))
        .await;
    stand.wait_driver_event(|event| matches!(event, Event::Connected)).await;
    stand
        .wait_gateway_event_for(
            RECONNECT,
            |event| matches!(event, GatewayEvent::TextRequest { input_id: Some(id), .. } if *id == input_id),
        )
        .await;
    stand.control(Control::ReleaseHolds, "release_holds").await;
    stand
        .wait_driver_event(|event| matches!(event, Event::Confirmed { .. }))
        .await;

    let history = stand
        .facade
        .read(Read::History {
            conversation_id: CONVERSATION_A.into(),
            before_seq: None,
            limit: 10,
        })
        .await
        .expect("history");
    let turns = history
        .entries
        .iter()
        .filter(|entry| entry.source_id == input_id)
        .count();
    if broken {
        assert!(turns >= 2, "сломанный dedup должен показать второй turn, а их {turns}");
    } else {
        assert_eq!(turns, 1, "dedup сервера: retransmit даёт один turn, а их {turns}");
    }
    stand.shutdown().await;
}

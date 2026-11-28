use std::time::Duration;

use serafima_ui_driver_harness::text::config::TextConfig;
use serafima_ui_driver_harness::text::transport::{TransportCommand, TransportEvent, TransportRequest};
use serafima_ui_driver_harness::text::transport_ui as text_ui;
use serafima_ui_driver_harness::ui::transport::spawn as spawn_actor;
use serafima_ui_driver_harness::ui_text_gateway::{Control, Event as GatewayEvent, TEXT_SERVER_ID, UiTextGateway};
use serde_json::json;

const TIMEOUT: Duration = Duration::from_secs(10);
const SETTLE: Duration = Duration::from_millis(1000);

fn text_frame(request_id: &str) -> TransportRequest {
    TransportRequest {
        ticket: 0,
        frame: json!({
            "request_id": request_id,
            "op": "get",
            "conversation_id": "a",
            "turn_id": "t1",
        })
        .to_string(),
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn lost_closes_hello_gate_until_real_ready() {
    let base = std::env::temp_dir().join(format!(
        "ui7-hello-gate-{}",
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let mut gateway = UiTextGateway::spawn(&base.join("state"), &base.join("data"));
    let actor = spawn_actor(gateway.config.clone());
    let text_config = TextConfig {
        protocol: serafima_ui_driver_harness::text::wire::TextProtocol::V1,
        server_id: TEXT_SERVER_ID.into(),
        url: String::new(),
        fingerprint: String::new(),
        token_file: gateway.config.token_file.clone(),
        data_dir: base.join("data"),
    };
    let mut transport = text_ui::spawn_ui(text_config, actor);

    let ready = tokio::time::timeout(TIMEOUT, transport.events.recv())
        .await
        .ok()
        .flatten();
    assert!(matches!(ready, Some(TransportEvent::Ready { .. })), "нет hello Ready");

    gateway.send(Control::RejectNextTextOp {
        code: "disconnected".into(),
    });
    transport
        .requests
        .send(TransportCommand::Request(text_frame("req-a")))
        .await
        .expect("отправка A");
    gateway
        .wait_event(
            TIMEOUT,
            |e| matches!(e, GatewayEvent::TextRequest { request_id, .. } if request_id == "req-a"),
        )
        .await;
    let lost_reason = loop {
        let event = tokio::time::timeout(TIMEOUT, transport.events.recv())
            .await
            .ok()
            .flatten();
        match event {
            Some(TransportEvent::Disconnected { reason }) => break reason,
            Some(_) => continue,
            None => panic!("нет Lost после кода disconnected"),
        }
    };
    assert!(lost_reason.contains("disconnected"), "Lost не с кодом disconnected");

    transport
        .requests
        .send(TransportCommand::Request(text_frame("req-b")))
        .await
        .expect("отправка B в окне после Lost");

    let mut written: Vec<String> = Vec::new();
    let settle = tokio::time::Instant::now() + SETTLE;
    while tokio::time::Instant::now() < settle {
        if let Some(GatewayEvent::TextRequest { request_id, .. }) = gateway
            .next_event(settle.saturating_duration_since(tokio::time::Instant::now()))
            .await
        {
            written.push(request_id);
        }
    }
    assert!(
        !written.iter().any(|id| id == "req-b"),
        "кадр из окна после Lost ушел в провод до Ready: {written:?}"
    );

    gateway.send(Control::DropAll);
    let reconnect = tokio::time::timeout(TIMEOUT, transport.events.recv())
        .await
        .ok()
        .flatten();
    assert!(
        matches!(reconnect, Some(TransportEvent::Ready { .. })),
        "нет reconnect Ready"
    );

    transport
        .requests
        .send(TransportCommand::Request(text_frame("req-c")))
        .await
        .expect("отправка C после Ready");
    gateway
        .wait_event(
            TIMEOUT,
            |e| matches!(e, GatewayEvent::TextRequest { request_id, .. } if request_id == "req-c"),
        )
        .await;
    assert!(
        !written.iter().any(|id| id == "req-b"),
        "req-b не должен был уйти ни до, ни после Ready: {written:?}"
    );
    gateway.shutdown().await;
}

use std::time::Duration;

use serafima_ui_driver_harness::text::config::TextConfig;
use serafima_ui_driver_harness::text::transport::{
    TransportCommand, TransportEvent, TransportHandle, TransportRequest,
};
use serafima_ui_driver_harness::text::transport_ui::spawn_ui;
use serafima_ui_driver_harness::text::wire::TextProtocol;
use serafima_ui_driver_harness::ui::UiError;
use serafima_ui_driver_harness::ui::transport::{ActorCommand, ActorHandle, ConnectionEvent};
use serde_json::{Value, json};
use tokio::sync::{broadcast, mpsc, oneshot};

fn hello(protocol: &str) -> Value {
    json!({"type":"hello","protocol":protocol,"server_id":"fixture","conversations":[{"conversation_id":"a","title":"A"}],"default_conversation_id":"a"})
}

async fn stand() -> (
    TransportHandle,
    broadcast::Sender<ConnectionEvent>,
    mpsc::Receiver<ActorCommand>,
) {
    let (commands, actor_requests) = mpsc::channel(8);
    let (connection, _) = broadcast::channel(16);
    let config = TextConfig {
        server_id: "fixture".into(),
        url: String::new(),
        fingerprint: String::new(),
        token_file: "unused".into(),
        data_dir: "unused".into(),
        protocol: TextProtocol::V2,
    };
    let transport = spawn_ui(
        config,
        ActorHandle {
            commands,
            connection: connection.clone(),
        },
    );
    tokio::time::timeout(Duration::from_secs(1), async {
        while connection.receiver_count() == 0 {
            tokio::task::yield_now().await;
        }
    })
    .await
    .unwrap();
    (transport, connection, actor_requests)
}

async fn event(transport: &mut TransportHandle) -> TransportEvent {
    tokio::time::timeout(Duration::from_secs(1), transport.events.recv())
        .await
        .unwrap()
        .unwrap()
}

fn request(id: &str, ticket: u64) -> TransportCommand {
    TransportCommand::Request(TransportRequest {
        ticket,
        frame: json!({"request_id":id,"op":"history","conversation_id":"a","before_seq":null,"limit":1}).to_string(),
    })
}

#[tokio::test(flavor = "multi_thread")]
async fn drop_cannot_restore_cached_hello_after_disconnect_and_rejected_epoch() {
    for rejected in [Some(hello("serafima.text.v1")), None] {
        let unsupported = rejected.is_none();
        let (mut transport, connection, mut requests) = stand().await;
        connection
            .send(ConnectionEvent::Ready {
                text_hello: Some(hello("serafima.text.v2")),
                directory_refresh_supported: false,
            })
            .unwrap();
        assert!(matches!(event(&mut transport).await, TransportEvent::Ready { .. }));
        connection.send(ConnectionEvent::Disconnected).unwrap();
        assert!(matches!(
            event(&mut transport).await,
            TransportEvent::Disconnected { .. }
        ));
        connection
            .send(ConnectionEvent::Ready { text_hello: rejected, directory_refresh_supported: false })
            .unwrap();
        if unsupported { assert!(matches!(event(&mut transport).await, TransportEvent::TextUnsupported)); }
        else { assert!(matches!(event(&mut transport).await, TransportEvent::HelloRejected { .. })); }
        transport
            .requests
            .send(TransportCommand::Drop {
                reason: "late old request".into(),
            })
            .await
            .unwrap();
        assert!(matches!(
            event(&mut transport).await,
            TransportEvent::Disconnected { .. }
        ));
        if unsupported { assert!(matches!(event(&mut transport).await, TransportEvent::TextUnsupported)); }
        assert!(
            tokio::time::timeout(Duration::from_millis(100), transport.events.recv())
                .await
                .is_err(),
            "Drop restored stale Ready"
        );
        transport.requests.send(request("blocked", 1)).await.unwrap();
        assert!(
            tokio::time::timeout(Duration::from_millis(100), requests.recv())
                .await
                .is_err(),
            "unvalidated epoch sent an RPC"
        );
        connection
            .send(ConnectionEvent::Ready {
                text_hello: Some(hello("serafima.text.v2")),
                directory_refresh_supported: false,
            })
            .unwrap();
        assert!(matches!(event(&mut transport).await, TransportEvent::Ready { .. }));
        transport.requests.send(request("allowed", 2)).await.unwrap();
        assert!(matches!(
            tokio::time::timeout(Duration::from_secs(1), requests.recv())
                .await
                .unwrap(),
            Some(ActorCommand::Rpc { .. })
        ));
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn old_request_loss_does_not_disconnect_a_new_validated_epoch() {
    let (mut transport, connection, mut requests) = stand().await;
    connection
        .send(ConnectionEvent::Ready {
            text_hello: Some(hello("serafima.text.v2")),
                directory_refresh_supported: false,
        })
        .unwrap();
    assert!(matches!(event(&mut transport).await, TransportEvent::Ready { .. }));
    transport.requests.send(request("old", 1)).await.unwrap();
    let ActorCommand::Rpc { respond, sent, .. } = requests.recv().await.unwrap() else {
        panic!("expected RPC")
    };
    sent.unwrap().send(()).unwrap();
    assert!(matches!(
        event(&mut transport).await,
        TransportEvent::Written { ticket: 1 }
    ));
    connection.send(ConnectionEvent::Disconnected).unwrap();
    assert!(matches!(
        event(&mut transport).await,
        TransportEvent::Disconnected { .. }
    ));
    connection
        .send(ConnectionEvent::Ready {
            text_hello: Some(hello("serafima.text.v2")),
                directory_refresh_supported: false,
        })
        .unwrap();
    assert!(matches!(event(&mut transport).await, TransportEvent::Ready { .. }));
    respond
        .send(Err(UiError::new("disconnected", "late old loss")))
        .unwrap();
    assert!(
        tokio::time::timeout(Duration::from_millis(100), transport.events.recv())
            .await
            .is_err(),
        "old request disconnected the new epoch"
    );
    transport.requests.send(request("new", 2)).await.unwrap();
    let ActorCommand::Rpc { respond, sent, .. } = tokio::time::timeout(Duration::from_secs(1), requests.recv())
        .await
        .unwrap()
        .unwrap()
    else {
        panic!("expected RPC")
    };
    sent.unwrap().send(()).unwrap();
    respond.send(Ok(json!({"entries":[],"next_before_seq":null}))).unwrap();
    assert!(matches!(
        event(&mut transport).await,
        TransportEvent::Written { ticket: 2 }
    ));
    assert!(matches!(event(&mut transport).await, TransportEvent::Frame(_)));
}

fn directory(provider: &str, revision: u64) -> Value {
    let mut value = hello("serafima.text.v2");
    value["conversations"].as_array_mut().unwrap().push(json!({"conversation_id":"issued", "title":"Новое обсуждение"}));
    json!({"provider_instance_id":provider, "resource_revision":format!("ws{revision}"), "hello":value})
}

async fn directory_request(
    transport: &TransportHandle,
    requests: &mut mpsc::Receiver<ActorCommand>,
) -> (oneshot::Sender<Result<Value, UiError>>, oneshot::Receiver<Result<(), String>>) {
    let (reply, acknowledged) = oneshot::channel();
    transport.requests.send(TransportCommand::RefreshDirectory { reply }).await.unwrap();
    let request = tokio::time::timeout(Duration::from_secs(1), requests.recv()).await.unwrap().unwrap();
    let ActorCommand::Rpc { op, input, respond, .. } = request else { panic!("expected directory RPC") };
    assert_eq!(op, "text.directory");
    assert_eq!(input, json!({}));
    (respond, acknowledged)
}

async fn enable_directory(transport: &mut TransportHandle, connection: &broadcast::Sender<ConnectionEvent>) {
    connection.send(ConnectionEvent::Ready {
        text_hello: Some(hello("serafima.text.v2")),
        directory_refresh_supported: true,
    }).unwrap();
    assert!(matches!(event(transport).await, TransportEvent::DirectorySupported));
    assert!(matches!(event(transport).await, TransportEvent::Ready { .. }));
}

#[tokio::test(flavor = "multi_thread")]
async fn directory_refresh_is_refused_on_static_server_before_rpc() {
    let (mut transport, connection, mut requests) = stand().await;
    connection.send(ConnectionEvent::Ready {
        text_hello: Some(hello("serafima.text.v2")), directory_refresh_supported: false,
    }).unwrap();
    assert!(matches!(event(&mut transport).await, TransportEvent::Ready { .. }));
    let (reply, acknowledged) = oneshot::channel();
    transport.requests.send(TransportCommand::RefreshDirectory { reply }).await.unwrap();
    assert!(tokio::time::timeout(Duration::from_secs(1), acknowledged).await.unwrap().unwrap().is_err());
    assert!(requests.try_recv().is_err());
}

#[tokio::test(flavor = "multi_thread")]
async fn directory_reply_from_old_connection_cannot_publish_into_new_epoch() {
    let (mut transport, connection, mut requests) = stand().await;
    enable_directory(&mut transport, &connection).await;
    let (respond, acknowledged) = directory_request(&transport, &mut requests).await;
    connection.send(ConnectionEvent::Disconnected).unwrap();
    assert!(matches!(event(&mut transport).await, TransportEvent::Disconnected { .. }));
    enable_directory(&mut transport, &connection).await;
    respond.send(Ok(directory("old-provider", 1))).unwrap();
    assert!(tokio::time::timeout(Duration::from_secs(1), acknowledged).await.unwrap().unwrap().is_err());
    assert!(transport.events.try_recv().is_err());
    let (respond, acknowledged) = directory_request(&transport, &mut requests).await;
    respond.send(Ok(directory("new-provider", 2))).unwrap();
    let TransportEvent::DirectoryReady { hello, provider_instance_id, reply } = event(&mut transport).await else { panic!("expected issued directory") };
    assert_eq!(provider_instance_id, "new-provider");
    assert_eq!(hello.conversations.len(), 2);
    reply.unwrap().send(Ok(())).unwrap();
    assert!(acknowledged.await.unwrap().is_ok());
}

#[tokio::test(flavor = "multi_thread")]
async fn concurrent_refresh_cannot_replace_bound_provider_or_roll_back_revision() {
    for replacement in [directory("foreign", 3), directory("assistant", 1)] {
        let (mut transport, connection, mut requests) = stand().await;
        enable_directory(&mut transport, &connection).await;
        let (first, first_ack) = directory_request(&transport, &mut requests).await;
        let (second, second_ack) = directory_request(&transport, &mut requests).await;
        first.send(Ok(directory("assistant", 2))).unwrap();
        let TransportEvent::DirectoryReady { reply, .. } = event(&mut transport).await else { panic!("expected directory") };
        reply.unwrap().send(Ok(())).unwrap();
        assert!(first_ack.await.unwrap().is_ok());
        second.send(Ok(replacement)).unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(1), second_ack).await.unwrap().unwrap().is_err());
        assert!(matches!(event(&mut transport).await, TransportEvent::DirectoryRejected { .. }));
        assert!(transport.events.try_recv().is_err());
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn catalog_only_negative_is_cleared_by_actual_disconnect_without_a_text_hello() {
    let (mut transport, connection, mut requests) = stand().await;
    connection.send(ConnectionEvent::Ready {text_hello:None,directory_refresh_supported:false}).unwrap();
    assert!(matches!(event(&mut transport).await,TransportEvent::TextUnsupported));
    connection.send(ConnectionEvent::Disconnected).unwrap();
    assert!(matches!(event(&mut transport).await,TransportEvent::Disconnected{..}));
    transport.requests.send(TransportCommand::Drop {reason:"late local cut".into()}).await.unwrap();
    assert!(matches!(event(&mut transport).await,TransportEvent::Disconnected{..}));
    assert!(tokio::time::timeout(Duration::from_millis(100),transport.events.recv()).await.is_err());
    connection.send(ConnectionEvent::Ready {text_hello:Some(hello("serafima.text.v2")),directory_refresh_supported:false}).unwrap();
    assert!(matches!(event(&mut transport).await,TransportEvent::Ready{..}));
    transport.requests.send(request("optional-now-supported",1)).await.unwrap();
    assert!(matches!(tokio::time::timeout(Duration::from_secs(1),requests.recv()).await.unwrap(),Some(ActorCommand::Rpc{..})));
}

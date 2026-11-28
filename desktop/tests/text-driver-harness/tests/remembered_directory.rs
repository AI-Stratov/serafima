use std::time::Duration;

use serafima_text_driver_harness::text::config::TextConfig;
use serafima_text_driver_harness::text::driver::{DriverCore, DriverHooks, Event, run};
use serafima_text_driver_harness::text::facade::Facade;
use serafima_text_driver_harness::text::store::Store;
use serafima_text_driver_harness::text::transport::{TransportEvent, TransportHandle};
use serafima_text_driver_harness::text::wire::{Conversation, Hello, Mode, TextProtocol};
use tokio::sync::{broadcast, mpsc, oneshot};

async fn until(events: &mut broadcast::Receiver<Event>, predicate: impl Fn(&Event) -> bool) {
    tokio::time::timeout(Duration::from_secs(2), async {
        loop {
            if predicate(&events.recv().await.unwrap()) {
                return;
            }
        }
    })
    .await
    .unwrap();
}

#[tokio::test]
async fn remembered_directory_does_not_keep_live_hello_or_admit_rejected_epoch_requests() {
    let root = std::env::temp_dir().join(format!(
        "directory-loss-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    let config = TextConfig {
        server_id: "server".into(),
        url: "wss://localhost/ws".into(),
        fingerprint: "a".repeat(64),
        token_file: root.join("unused"),
        data_dir: root.clone(),
        protocol: TextProtocol::V2,
    };
    let store = Store::open(&root).unwrap();
    let (requests, mut received) = mpsc::channel(8);
    let (events, event_rx) = mpsc::channel(8);
    let (core, commands, command_rx, mut emitted) = DriverCore::with_transport(
        config,
        store,
        DriverHooks::default(),
        TransportHandle::new(requests, event_rx, None),
    );
    let facade = Facade::new(commands);
    let (shutdown, stop) = oneshot::channel();
    let task = tokio::spawn(run(core, command_rx, stop));
    let hello = Hello {
        server_id: "server".into(),
        conversations: vec![Conversation {
            conversation_id: "a".into(),
            title: "A".into(),
        }],
        default_conversation_id: "a".into(),
    };
    events
        .send(TransportEvent::Ready { hello: hello.clone() })
        .await
        .unwrap();
    until(&mut emitted, |e| matches!(e, Event::Connected)).await;
    for loss in [
        TransportEvent::Disconnected {
            reason: "physical loss".into(),
        },
        TransportEvent::HelloRejected {
            reason: "wrong protocol".into(),
        },
    ] {
        events.send(loss).await.unwrap();
        until(&mut emitted, |e| matches!(e, Event::Disconnected { .. })).await;
        let snapshot = facade.peek().await.unwrap();
        assert!(!snapshot.connected);
        assert!(snapshot.hello.is_none());
        assert_eq!(snapshot.remembered_directory, Some(hello.clone()));
    }
    let local = facade
        .submit("a".into(), "pending without live hello".into(), Mode::Queued, None)
        .await
        .unwrap();
    assert!(
        tokio::time::timeout(Duration::from_millis(100), received.recv())
            .await
            .is_err()
    );
    let before = facade.peek().await.unwrap();
    assert_eq!(before.commands.len(), 1);
    assert_eq!(before.commands[0].local_id, local);
    events
        .send(TransportEvent::Ready { hello: hello.clone() })
        .await
        .unwrap();
    until(&mut emitted, |e| matches!(e, Event::Connected)).await;
    assert!(
        tokio::time::timeout(Duration::from_secs(1), received.recv())
            .await
            .unwrap()
            .is_some()
    );
    let after = facade.peek().await.unwrap();
    assert_eq!(after.commands, before.commands);
    assert_eq!(after.remembered_directory, Some(hello));
    shutdown.send(()).unwrap();
    task.await.unwrap();
    std::fs::remove_dir_all(root).unwrap();
}

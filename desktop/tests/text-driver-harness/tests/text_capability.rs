use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::Duration;

use serafima_text_driver_harness::text::config::TextConfig;
use serafima_text_driver_harness::text::driver::{Command, DriverCore, DriverHooks, Event, Read, run};
use serafima_text_driver_harness::text::facade::Facade;
use serafima_text_driver_harness::text::store::Store;
use serafima_text_driver_harness::text::transport::{TransportEvent, TransportHandle};
use serafima_text_driver_harness::text::wire::{Conversation, Hello, Mode, TextProtocol};
use tokio::sync::{broadcast, mpsc, oneshot};

async fn event(events: &mut broadcast::Receiver<Event>, predicate: impl Fn(&Event) -> bool) {
    tokio::time::timeout(Duration::from_secs(1), async {
        loop { if predicate(&events.recv().await.unwrap()) { return; } }
    }).await.unwrap();
}

fn image(path: &Path) -> BTreeMap<PathBuf, Vec<u8>> {
    let mut files = BTreeMap::new();
    for entry in std::fs::read_dir(path).unwrap() {
        let entry = entry.unwrap();
        if entry.file_type().unwrap().is_file() { files.insert(entry.path(), std::fs::read(entry.path()).unwrap()); }
    }
    files
}

#[tokio::test]
async fn actual_facade_rejects_known_unsupported_without_writes_then_offline_unknown_recovers() {
    let root = std::env::temp_dir().join(format!("text-capability-{}", std::process::id()));
    std::fs::create_dir(&root).unwrap();
    std::fs::write(root.join("drafts.json"), b"protected synthetic draft bytes").unwrap();
    let config = TextConfig { server_id:"fixture".into(),url:"wss://localhost/ws".into(),fingerprint:"a".repeat(64),token_file:root.join("unused"),data_dir:root.clone(),protocol:TextProtocol::V2 };
    let store = Store::open(&root).unwrap();
    let (requests, mut received) = mpsc::channel(8);
    let (events, event_rx) = mpsc::channel(8);
    let (core, commands, command_rx, mut emitted) = DriverCore::with_transport(config, store, DriverHooks::default(), TransportHandle::new(requests,event_rx,None));
    let facade = Facade::new(commands.clone());
    let (shutdown, stop) = oneshot::channel();
    let task = tokio::spawn(run(core,command_rx,stop));
    let hello = Hello { server_id:"fixture".into(),conversations:vec![Conversation{conversation_id:"a".into(),title:"A".into()}],default_conversation_id:"a".into() };
    events.send(TransportEvent::Ready {hello:hello.clone()}).await.unwrap();
    event(&mut emitted,|e|matches!(e,Event::Connected)).await;
    events.send(TransportEvent::Disconnected {reason:"offline unknown".into()}).await.unwrap();
    event(&mut emitted,|e|matches!(e,Event::Disconnected{..})).await;
    let first = facade.submit("a".into(),"cached offline pending".into(),Mode::Queued,None).await.unwrap();
    let (reply, pending) = oneshot::channel();
    commands.send(Command::Read {read:Read::History {conversation_id:"a".into(),before_seq:None,limit:1},reply}).await.unwrap();
    let before = facade.peek().await.unwrap();
    assert_eq!(before.commands.len(),1);
    let bytes = image(&root);
    events.send(TransportEvent::TextUnsupported).await.unwrap();
    event(&mut emitted,|e|matches!(e,Event::HelloRejected{..})).await;
    assert_eq!(tokio::time::timeout(Duration::from_secs(1),pending).await.unwrap().unwrap().unwrap_err(),"native_text_unsupported");
    assert_eq!(tokio::time::timeout(Duration::from_secs(1),facade.read(Read::History {conversation_id:"a".into(),before_seq:None,limit:1})).await.unwrap().unwrap_err(),"native_text_unsupported");
    assert_eq!(facade.submit("a".into(),"must not append".into(),Mode::Queued,None).await.unwrap_err(),"native_text_unsupported");
    assert_eq!(facade.cancel("a".into(),"old-turn".into()).await.unwrap_err(),"native_text_unsupported");
    assert_eq!(facade.retry(first.clone()).await.unwrap_err(),"native_text_unsupported");
    assert_eq!(facade.refresh_directory().await.unwrap_err(),"native_text_unsupported");
    let rejected = facade.peek().await.unwrap();
    assert_eq!(rejected.commands,before.commands);
    assert_eq!(rejected.remembered_directory,Some(hello.clone()));
    assert_eq!(image(&root),bytes);
    assert!(received.try_recv().is_err());
    events.send(TransportEvent::Disconnected {reason:"actual connection lost".into()}).await.unwrap();
    event(&mut emitted,|e|matches!(e,Event::Disconnected{reason} if reason=="actual connection lost")).await;
    let second = facade.submit("a".into(),"allowed offline unknown".into(),Mode::Queued,None).await.unwrap();
    assert_ne!(first,second);
    let offline = facade.peek().await.unwrap();
    assert_eq!(offline.commands.len(),2);
    events.send(TransportEvent::Ready {hello}).await.unwrap();
    event(&mut emitted,|e|matches!(e,Event::Connected)).await;
    assert!(tokio::time::timeout(Duration::from_secs(1),received.recv()).await.unwrap().is_some());
    assert_eq!(facade.peek().await.unwrap().commands,offline.commands);
    shutdown.send(()).unwrap();task.await.unwrap();
    std::fs::remove_dir_all(root).unwrap();
}

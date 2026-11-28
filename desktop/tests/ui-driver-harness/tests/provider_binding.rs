use std::path::{Path, PathBuf};
use std::time::Duration;

use serafima_ui_driver_harness::text::config::TextConfig;
use serafima_ui_driver_harness::text::driver::{DriverCore, DriverHooks, Read, run};
use serafima_ui_driver_harness::text::facade::Facade;
use serafima_ui_driver_harness::text::store::Store;
use serafima_ui_driver_harness::text::transport::{TransportCommand, TransportEvent, TransportHandle};
use serafima_ui_driver_harness::text::wire::{Conversation, Hello, Mode, TextProtocol};
use serafima_ui_driver_harness::ui::drafts::{DraftKey, Drafts};
use serde_json::json;
use tokio::sync::{mpsc, oneshot};

struct Stand {
    root: PathBuf,
    facade: Facade,
    incoming: mpsc::Sender<TransportEvent>,
    requests: mpsc::Receiver<TransportCommand>,
    shutdown: oneshot::Sender<()>,
    task: tokio::task::JoinHandle<()>,
}

fn root(tag: &str) -> PathBuf {
    std::env::temp_dir().join(format!("workspace-provider-{tag}-{}-{}", std::process::id(), std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()))
}

fn start(root: &Path, protocol: TextProtocol) -> Stand {
    let config = TextConfig {
        server_id: "server".into(), url: "wss://localhost/ws".into(), fingerprint: "a".repeat(64),
        token_file: root.join("unused"), data_dir: root.join("text"), protocol,
    };
    let store = Store::open(&config.data_dir).unwrap();
    let (requests, received) = mpsc::channel(8);
    let (incoming, events) = mpsc::channel(8);
    let (core, commands, command_rx, _) = DriverCore::with_transport(config, store, DriverHooks::default(), TransportHandle::new(requests, events, None));
    let facade = Facade::new(commands);
    let (shutdown, stop) = oneshot::channel();
    let task = tokio::spawn(run(core, command_rx, stop));
    Stand { root:root.to_path_buf(), facade, incoming, requests: received, shutdown, task }
}

fn hello() -> Hello {
    Hello {server_id:"server".into(), conversations:vec![Conversation {conversation_id:"main".into(), title:"Сима".into()}], default_conversation_id:"main".into()}
}

async fn ready(stand: &Stand, dynamic: bool) {
    if dynamic {stand.incoming.send(TransportEvent::DirectorySupported).await.unwrap();}
    stand.incoming.send(TransportEvent::Ready { hello: hello() }).await.unwrap();
}

async fn directory(stand: &Stand, provider: &str) -> Result<(), String> {
    let (reply, acknowledged) = oneshot::channel();
    stand.incoming.send(TransportEvent::DirectoryReady { hello:hello(), provider_instance_id:provider.into(), reply:Some(reply) }).await.unwrap();
    tokio::time::timeout(Duration::from_secs(2), acknowledged).await.unwrap().unwrap()
}

async fn request(stand: &mut Stand) -> TransportCommand {
    tokio::time::timeout(Duration::from_secs(2), stand.requests.recv()).await.unwrap().unwrap()
}

async fn disconnect(stand: &Stand) {
    stand.incoming.send(TransportEvent::Disconnected {reason:"network loss".into()}).await.unwrap();
    tokio::time::timeout(Duration::from_secs(2), async {
        while stand.facade.peek().await.unwrap().connected {tokio::task::yield_now().await;}
    }).await.unwrap();
}

async fn stop(stand: Stand) {
    stand.shutdown.send(()).unwrap();
    stand.task.await.unwrap();
    tokio::time::timeout(Duration::from_secs(2), async {
        loop {
            if std::fs::File::open(stand.root.join("text/text-client.lock")).unwrap().try_lock().is_ok() {break;}
            tokio::task::yield_now().await;
        }
    }).await.unwrap();
}

async fn adopt(stand: &mut Stand, provider: &str) {
    ready(stand, true).await;
    directory(stand, provider).await.unwrap();
    while let Ok(command) = stand.requests.try_recv() {
        assert!(matches!(command, TransportCommand::RefreshDirectory { .. }));
    }
    assert!(stand.facade.peek().await.unwrap().connected);
}

fn draft(root: &Path) -> Vec<u8> {
    let mut drafts = Drafts::open(root).unwrap();
    drafts.save(DraftKey {owner:"client:assistant".into(), surface:"surface:assistant_panel".into(), context_contract:"ui.empty.v1".into(), scope_key:"assistant:main".into()}, json!({"text":"unsent private draft"}), "1".into()).unwrap();
    std::fs::read(root.join("drafts.json")).unwrap()
}

async fn wrong_provider(cold: bool, cache_fault: Option<&str>) {
    let root = root(if cold {"cold"} else {"reconnect"});
    let mut stand = start(&root, TextProtocol::V2);
    adopt(&mut stand, "assistant-a").await;
    disconnect(&stand).await;
    let local = stand.facade.submit("main".into(), "private pending input".into(), Mode::Queued, None).await.unwrap();
    let draft_bytes = draft(&root);
    if cold {
        stop(stand).await;
        match cache_fault {
            Some("truncate") => std::fs::write(root.join("text/known-directory.json"), "{").unwrap(),
            Some("delete") => std::fs::remove_file(root.join("text/known-directory.json")).unwrap(),
            _ => {}
        }
        stand = start(&root, TextProtocol::V2);
    }
    let facade = stand.facade.clone();
    let history = tokio::spawn(async move {facade.read(Read::History {conversation_id:"main".into(), before_seq:None, limit:10}).await});
    ready(&stand, true).await;
    assert!(matches!(request(&mut stand).await, TransportCommand::RefreshDirectory { .. }), "pending input/history escaped before provider verification");
    assert!(directory(&stand, "assistant-b").await.is_err());
    let snapshot = stand.facade.peek().await.unwrap();
    assert!(!snapshot.connected);
    assert!(snapshot.hello.is_none());
    assert_eq!(snapshot.conversation_provider_instance_id.as_deref(), Some("assistant-a"));
    assert_eq!(snapshot.commands[0].local_id, local);
    assert!(stand.requests.try_recv().is_err());
    assert_eq!(std::fs::read(root.join("drafts.json")).unwrap(), draft_bytes);
    history.abort();
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

#[tokio::test]
async fn different_provider_after_reconnect_cannot_send_pending_input_or_history() {
    wrong_provider(false, None).await;
}

#[tokio::test]
async fn different_provider_after_cold_reopen_cannot_send_pending_input_or_history() {
    wrong_provider(true, None).await;
}

#[tokio::test]
async fn truncated_directory_cache_cannot_erase_authoritative_provider() {
    wrong_provider(true, Some("truncate")).await;
}

#[tokio::test]
async fn deleted_directory_cache_cannot_erase_authoritative_provider() {
    wrong_provider(true, Some("delete")).await;
}

#[tokio::test]
async fn bound_provider_cannot_be_dropped_by_static_or_protocol_downgrade() {
    let root = root("downgrade");
    let mut stand = start(&root, TextProtocol::V2);
    adopt(&mut stand, "assistant-a").await;
    disconnect(&stand).await;
    stand.facade.submit("main".into(), "private input".into(), Mode::Queued, None).await.unwrap();
    stop(stand).await;
    let mut stand = start(&root, TextProtocol::V1);
    ready(&stand, false).await;
    tokio::time::sleep(Duration::from_millis(20)).await;
    assert!(!stand.facade.peek().await.unwrap().connected, "protocol change erased provider identity");
    assert!(stand.requests.try_recv().is_err());
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

#[tokio::test]
async fn legacy_static_first_adoption_retains_input_id_and_draft_bytes() {
    let root = root("legacy");
    let stand = start(&root, TextProtocol::V2);
    ready(&stand, false).await;
    tokio::time::timeout(Duration::from_secs(2), async {while !stand.facade.peek().await.unwrap().connected {tokio::task::yield_now().await;}}).await.unwrap();
    disconnect(&stand).await;
    let local = stand.facade.submit("main".into(), "legacy input".into(), Mode::Queued, None).await.unwrap();
    let before = stand.facade.peek().await.unwrap().commands;
    let draft_bytes = draft(&root);
    stop(stand).await;
    let mut stand = start(&root, TextProtocol::V2);
    ready(&stand, true).await;
    assert!(matches!(request(&mut stand).await, TransportCommand::RefreshDirectory { .. }));
    directory(&stand, "assistant-a").await.unwrap();
    let TransportCommand::Request(request) = request(&mut stand).await else {panic!("pending submit missing after verified adoption")};
    let frame:serde_json::Value = serde_json::from_str(&request.frame).unwrap();
    assert_eq!(frame["op"], "submit");
    assert_eq!(frame["text"], "legacy input");
    let after = stand.facade.peek().await.unwrap();
    assert_eq!(after.commands[0].local_id, local);
    assert_eq!(after.commands[0].mutation, before[0].mutation);
    assert_eq!(std::fs::read(root.join("drafts.json")).unwrap(), draft_bytes);
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

#[tokio::test]
async fn first_provider_binding_must_be_durable_before_ready_or_pending_replay() {
    let root = root("persistence");
    let mut stand = start(&root, TextProtocol::V2);
    stand.facade.submit("main".into(), "private input".into(), Mode::Queued, None).await.unwrap();
    std::fs::create_dir(root.join("text/.text-outbox.json_tmp")).unwrap();
    ready(&stand, true).await;
    assert!(matches!(request(&mut stand).await, TransportCommand::RefreshDirectory { .. }));
    assert!(directory(&stand, "assistant-a").await.is_err());
    assert!(!stand.facade.peek().await.unwrap().connected);
    assert!(stand.requests.try_recv().is_err());
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

#[tokio::test]
async fn bound_main_input_and_draft_resume_after_switch_to_static_identity_directory() {
    let root = root("workspace-disabled");
    let mut stand = start(&root, TextProtocol::V2);
    adopt(&mut stand, "assistant-a").await;
    disconnect(&stand).await;
    stand.facade.submit("main".into(), "pending after removing workspace".into(), Mode::Queued, None).await.unwrap();
    let commands = stand.facade.peek().await.unwrap().commands;
    let draft_bytes = draft(&root);
    stop(stand).await;
    let mut stand = start(&root, TextProtocol::V2);
    ready(&stand, true).await;
    assert!(matches!(request(&mut stand).await, TransportCommand::RefreshDirectory { .. }));
    assert!(!stand.facade.peek().await.unwrap().connected);
    directory(&stand, "assistant-a").await.unwrap();
    let TransportCommand::Request(request) = request(&mut stand).await else {panic!("bound main submit did not resume")};
    let frame:serde_json::Value = serde_json::from_str(&request.frame).unwrap();
    assert_eq!(frame["text"], "pending after removing workspace");
    let after = stand.facade.peek().await.unwrap();
    assert!(after.connected);
    assert_eq!(after.conversation_provider_instance_id.as_deref(), Some("assistant-a"));
    assert_eq!(after.commands[0].mutation, commands[0].mutation);
    assert_eq!(std::fs::read(root.join("drafts.json")).unwrap(), draft_bytes);
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

async fn accept_directory(stand: &mut Stand, directory: Hello) {
    stand.incoming.send(TransportEvent::DirectorySupported).await.unwrap();
    stand.incoming.send(TransportEvent::Ready {hello:directory.clone()}).await.unwrap();
    assert!(matches!(request(stand).await, TransportCommand::RefreshDirectory { .. }));
    let (reply, response) = oneshot::channel();
    stand.incoming.send(TransportEvent::DirectoryReady {hello:directory, provider_instance_id:"assistant-a".into(), reply:Some(reply)}).await.unwrap();
    response.await.unwrap().unwrap();
}

#[tokio::test]
async fn workspace_scope_is_not_retargeted_and_resumes_same_intent_after_reenable() {
    let root = root("workspace-roundtrip");
    let mut workspace = hello();
    workspace.conversations.push(Conversation {conversation_id:"old-scope".into(), title:"Старая задача".into()});
    let mut stand = start(&root, TextProtocol::V2);
    accept_directory(&mut stand, workspace.clone()).await;
    disconnect(&stand).await;
    let local = stand.facade.submit("old-scope".into(), "original pending input".into(), Mode::Queued, None).await.unwrap();
    let before = stand.facade.peek().await.unwrap().commands[0].clone();
    stop(stand).await;
    let mut stand = start(&root, TextProtocol::V2);
    accept_directory(&mut stand, hello()).await;
    let TransportCommand::Request(sent) = request(&mut stand).await else {panic!("expected retained scoped input")};
    let rejected:serde_json::Value = serde_json::from_str(&sent.frame).unwrap();
    assert_eq!(rejected["conversation_id"], "old-scope");
    assert_eq!(rejected["text"], "original pending input");
    stand.incoming.send(TransportEvent::Written {ticket:sent.ticket}).await.unwrap();
    stand.incoming.send(TransportEvent::Frame(json!({"request_id":rejected["request_id"], "ok":false, "error":{"code":"not_found", "message":"Разговор недоступен"}}).to_string())).await.unwrap();
    tokio::time::timeout(Duration::from_secs(2), async {
        while stand.facade.peek().await.unwrap().commands[0].state != serafima_ui_driver_harness::text::store::CommandState::Blocked {tokio::task::yield_now().await;}
    }).await.unwrap();
    stop(stand).await;
    let mut stand = start(&root, TextProtocol::V2);
    accept_directory(&mut stand, workspace).await;
    assert!(stand.requests.try_recv().is_err());
    stand.facade.retry(local).await.unwrap();
    let TransportCommand::Request(sent) = request(&mut stand).await else {panic!("same scoped intent did not resume")};
    let resumed:serde_json::Value = serde_json::from_str(&sent.frame).unwrap();
    assert_eq!(resumed["conversation_id"], rejected["conversation_id"]);
    assert_eq!(resumed["input_id"], rejected["input_id"]);
    assert_eq!(resumed["text"], rejected["text"]);
    let after = stand.facade.peek().await.unwrap().commands[0].clone();
    assert_eq!(after.mutation, before.mutation);
    assert_eq!(after.intent_sha256, before.intent_sha256);
    stop(stand).await;
    std::fs::remove_dir_all(root).unwrap();
}

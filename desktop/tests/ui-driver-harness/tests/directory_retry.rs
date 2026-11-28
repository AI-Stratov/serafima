// Проверка повторного запроса каталога и сохранности ввода.
use std::time::Duration;
use serde_json::{Value,json};
use tokio::sync::{broadcast,mpsc,oneshot};
use serafima_ui_driver_harness::text::config::TextConfig;
use serafima_ui_driver_harness::text::driver::{DriverCore,DriverHooks,run};
use serafima_ui_driver_harness::text::facade::Facade;
use serafima_ui_driver_harness::text::store::Store;
use serafima_ui_driver_harness::text::transport_ui::spawn_ui;
use serafima_ui_driver_harness::text::wire::{Mode,TextProtocol};
use serafima_ui_driver_harness::ui::UiError;
use serafima_ui_driver_harness::ui::transport::{ActorCommand,ActorHandle,ConnectionEvent};

fn hello() -> Value {
    json!({"type":"hello","protocol":"serafima.text.v2","server_id":"retry-server","conversations":[{"conversation_id":"main","title":"Synthetic"}],"default_conversation_id":"main"})
}
fn directory() -> Value {
    json!({"provider_instance_id":"assistant","resource_revision":"ws1","hello":hello()})
}
async fn rpc(requests:&mut mpsc::Receiver<ActorCommand>) -> oneshot::Sender<Result<Value,UiError>> {
    let request=tokio::time::timeout(Duration::from_secs(2),requests.recv()).await.unwrap().unwrap();
    let ActorCommand::Rpc{op,input,respond,..}=request else{panic!("unexpected actor command")};
    assert_eq!(op,"text.directory");
    assert_eq!(input,json!({}));
    respond
}

async fn recover(initially_bound: bool) {
    let root=std::env::temp_dir().join(format!("workspace-directory-retry-{}-{}",std::process::id(),std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
    std::fs::create_dir_all(&root).unwrap();
    let config=TextConfig{server_id:"retry-server".into(),url:"wss://localhost/unused".into(),fingerprint:"a".repeat(64),token_file:root.join("unused-token"),data_dir:root.clone(),protocol:TextProtocol::V2};
    let store=Store::open(&root).unwrap();
    let (commands,mut requests)=mpsc::channel(8);
    let (connection,_)=broadcast::channel(16);
    let transport=spawn_ui(config.clone(),ActorHandle{commands,connection:connection.clone()});
    tokio::time::timeout(Duration::from_secs(2),async{while connection.receiver_count()==0{tokio::task::yield_now().await;}}).await.unwrap();
    let (driver,commands,received,_)=DriverCore::with_transport(config,store,DriverHooks::default(),transport);
    let facade=Facade::new(commands);
    let (stop,stopping)=oneshot::channel();
    let task=tokio::spawn(run(driver,received,stopping));
    connection.send(ConnectionEvent::Ready{text_hello:Some(hello()),directory_refresh_supported:true}).unwrap();
    if initially_bound {
        rpc(&mut requests).await.send(Ok(directory())).unwrap();
        tokio::time::timeout(Duration::from_secs(2),async{while !facade.peek().await.unwrap().connected{tokio::task::yield_now().await;}}).await.unwrap();
        let current=facade.clone();
        let failed=tokio::spawn(async move{current.refresh_directory().await});
        rpc(&mut requests).await.send(Err(UiError::new("directory_unavailable","synthetic recoverable directory lookup failure"))).unwrap();
        assert!(failed.await.unwrap().is_err());
    } else {
        rpc(&mut requests).await.send(Err(UiError::new("directory_unavailable","synthetic first directory lookup failure"))).unwrap();
    }
    tokio::time::timeout(Duration::from_secs(2),async{while facade.peek().await.unwrap().connected{tokio::task::yield_now().await;}}).await.unwrap();
    let pending=facade.submit("main".into(),"synthetic unsent input".into(),Mode::Queued,None).await.unwrap();
    let before=facade.peek().await.unwrap();
    if initially_bound {
        let current=facade.clone();
        let refused=tokio::spawn(async move{current.refresh_directory().await});
        let mut foreign=directory();
        foreign["provider_instance_id"]=json!("foreign");
        rpc(&mut requests).await.send(Ok(foreign)).unwrap();
        assert!(refused.await.unwrap().is_err());
        assert!(!facade.peek().await.unwrap().connected);
        assert!(requests.try_recv().is_err());
    }
    let current=facade.clone();
    let mut retry=tokio::spawn(async move{current.refresh_directory().await});
    let (rpc_emitted,retry_result)=tokio::select! {
        result=&mut retry => (false,result.unwrap()),
        request=requests.recv() => {
            let ActorCommand::Rpc{op,respond,..}=request.unwrap() else{panic!("unexpected actor command")};
            assert_eq!(op,"text.directory");
            respond.send(Ok(directory())).unwrap();
            (true,tokio::time::timeout(Duration::from_secs(2),&mut retry).await.unwrap().unwrap())
        }
        _=tokio::time::sleep(Duration::from_secs(2))=>panic!("explicit directory retry did not complete"),
    };
    let after=facade.peek().await.unwrap();
    let result=json!({"rpc_emitted":rpc_emitted,"retry_result":retry_result,"before_connected":before.connected,"before_directory_refresh_supported":before.directory_refresh_supported,"provider":before.conversation_provider_instance_id,"after_connected":after.connected,"pending_local_id":pending,"pending_commands":after.commands.len(),"same_pending_identity":after.commands[0].local_id==before.commands[0].local_id,"connection_ready_events_sent":1,"connection_disconnected_events_sent":0,"transport":"actual spawn_ui with actor RPC channel boundary"});
    println!("{}",result);
    stop.send(()).unwrap();
    task.await.unwrap();
    std::fs::remove_dir_all(root).unwrap();
    assert_eq!(after.commands[0].mutation,before.commands[0].mutation);
    assert_eq!(after.commands[0].local_seq,before.commands[0].local_seq);
    assert_eq!(after.commands[0].intent_sha256,before.commands[0].intent_sha256);
    assert!(rpc_emitted&&retry_result.is_ok()&&after.connected,"a single recoverable directory RPC failure permanently disabled retries until external reconnect/app restart");
}

#[tokio::test(flavor="multi_thread")]
async fn transient_directory_error_can_be_retried_without_restarting_healthy_ui_connection() {
    recover(true).await;
}

#[tokio::test(flavor="multi_thread")]
async fn failed_first_directory_read_can_be_retried_before_provider_adoption() {
    recover(false).await;
}

use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::time::Duration;

use serafima_ui_driver_harness::client_state::DirLock;
use serafima_ui_driver_harness::text::store::Store;
use serafima_ui_driver_harness::text::wire::TextProtocol;
use serafima_ui_driver_harness::ui::UiError;
use serafima_ui_driver_harness::ui::config::UiConfig;
use serafima_ui_driver_harness::ui::controller::Controller;
use serafima_ui_driver_harness::ui::transport::{ActorCommand, ActorHandle, ConnectionEvent, OP_CATALOG, RPC_TEXT};
use serde_json::Value;
use serde_json::json;
use tokio::sync::oneshot;

struct Gateway {
    child: Child,
    input: ChildStdin,
    output: BufReader<ChildStdout>,
    root: PathBuf,
}

impl Gateway {
    fn start() -> (Self, UiConfig) {
        let root = std::env::temp_dir().join(format!(
            "outcomes-gateway-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&root).unwrap();
        let python = std::env::var("OUTCOMES_TEST_PYTHON").expect("OUTCOMES_TEST_PYTHON required");
        let mut child = Command::new(python)
            .arg(concat!(env!("CARGO_MANIFEST_DIR"), "/scripts/outcomes_gateway.py"))
            .arg(&root)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(std::fs::File::create(root.join("gateway.stderr")).unwrap())
            .spawn()
            .unwrap();
        let input = child.stdin.take().unwrap();
        let output = BufReader::new(child.stdout.take().unwrap());
        let mut gateway = Self {
            child,
            input,
            output,
            root,
        };
        let value = gateway.read();
        let config = gateway.root.join("config.json");
        std::fs::write(&config, value.to_string()).unwrap();
        let config = UiConfig::load(&config).unwrap();
        (gateway, config)
    }

    fn read(&mut self) -> Value {
        let mut line = String::new();
        let count = self.output.read_line(&mut line).unwrap();
        assert!(
            count > 0,
            "gateway exited: {:?}; {}",
            self.child.try_wait(),
            std::fs::read_to_string(self.root.join("gateway.stderr")).unwrap_or_default()
        );
        serde_json::from_str(&line).unwrap()
    }

    fn stats(&mut self) -> Value {
        writeln!(self.input, "stats").unwrap();
        self.input.flush().unwrap();
        self.read()
    }

    fn release_hello(&mut self) {
        writeln!(self.input, "release").unwrap();
        self.input.flush().unwrap();
        assert_eq!(self.read()["released"], true);
    }
}

impl Drop for Gateway {
    fn drop(&mut self) {
        let _ = writeln!(self.input, "stop");
        let deadline = std::time::Instant::now() + Duration::from_secs(5);
        while self.child.try_wait().unwrap_or(None).is_none() && std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

async fn text_lease_released(config: &UiConfig) {
    tokio::time::timeout(Duration::from_secs(5), async {
        loop {
            if let Ok(lease) = DirLock::acquire(&config.data_dir.join("text")) {
                drop(lease);
                break;
            }
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
    })
    .await
    .unwrap();
}

async fn actor_rpc(actor: &ActorHandle, op: &str, input: Value) -> (Result<Value, UiError>, bool) {
    let (respond, response) = oneshot::channel();
    let (sent, written) = oneshot::channel();
    actor
        .commands
        .send(ActorCommand::Rpc {
            group: "boundary-test".into(),
            op: op.into(),
            input,
            respond,
            sent: Some(sent),
        })
        .await
        .unwrap();
    let result = tokio::time::timeout(Duration::from_secs(10), response)
        .await
        .unwrap()
        .unwrap();
    (result, written.await.is_ok())
}

#[tokio::test(flavor = "multi_thread")]
async fn ui_actor_admits_catalog_but_rejects_text_for_wrong_inner_version() {
    serafima_text_driver_harness::test_support::init_crypto();
    let (mut gateway, mut config) = Gateway::start();
    config.text_protocol = TextProtocol::V1;
    let actor = serafima_ui_driver_harness::ui::transport::spawn(config);
    let mut connection = actor.connection.subscribe();
    gateway.release_hello();
    let ready = tokio::time::timeout(Duration::from_secs(10), connection.recv())
        .await
        .unwrap()
        .unwrap();
    assert!(
        matches!(ready, ConnectionEvent::Ready {text_hello:Some(ref value), ..} if value["protocol"] == "serafima.text.v2")
    );
    let (catalog, text) = tokio::join!(
        actor_rpc(&actor, OP_CATALOG, json!({})),
        actor_rpc(
            &actor,
            RPC_TEXT,
            json!({"request_id":"late-request","op":"submit","conversation_id":"c1","input_id":"late-input","text":"Не отправлять","mode":"queued"})
        ),
    );
    let (catalog, catalog_written) = catalog;
    let (text, text_written) = text;
    assert!(catalog_written);
    assert_eq!(catalog.unwrap()["server_id"], "ui-gw-test");
    let stats = gateway.stats();
    assert!(text.is_err(), "unvalidated text request reached gateway: {}", stats);
    assert_eq!(text.unwrap_err().code, "hello_rejected");
    assert!(!text_written);
    assert!(stats["submits"].as_array().unwrap().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn configured_v2_reads_real_python_gateway_and_preserves_v1_pending_identity() {
    serafima_text_driver_harness::test_support::init_crypto();
    let (mut gateway, config) = Gateway::start();
    let mut old_config = config.clone();
    old_config.text_protocol = TextProtocol::V1;
    let profile = r#"{"client_instances":[]}"#;
    let old = Controller::start_with_profile(old_config, profile).unwrap();
    let mut events = old.text_events();
    gateway.release_hello();
    let submitted = old
        .text_submit(
            "c1".into(),
            "Сохранённый ввод до обновления".into(),
            Some("queued".into()),
            None,
        )
        .await
        .unwrap();
    tokio::time::timeout(Duration::from_secs(10), async {
        loop {
            let event = events.recv().await.unwrap();
            if event["kind"] == "hello_rejected" {
                assert!(event["reason"].as_str().unwrap().contains("serafima.text.v2"));
                break;
            }
        }
    })
    .await
    .unwrap();
    assert_eq!(old.text_snapshot().await.unwrap()["connected"], false);
    let rejected = gateway.stats();
    assert!(rejected["submits"].as_array().unwrap().is_empty());
    assert!(
        rejected["wire"]
            .as_array()
            .unwrap()
            .iter()
            .any(|event| event["event"] == "accept" && event["selected"] == "serafima.ui.v1")
    );
    assert!(
        rejected["wire"]
            .as_array()
            .unwrap()
            .iter()
            .any(|event| event["event"] == "hello_sent"
                && event["hello"]["text_hello"]["protocol"] == "serafima.text.v2"
                && event["hello"]["text_hello"]["server_id"] == config.server_id)
    );
    drop(old);
    text_lease_released(&config).await;
    let before = Store::read_snapshot(&config.data_dir.join("text")).unwrap();
    assert_eq!(before.len(), 1);
    assert_eq!(before[0].local_id, submitted["local_id"].as_str().unwrap());

    let upgraded = Controller::start_with_profile(config.clone(), profile).unwrap();
    tokio::time::timeout(Duration::from_secs(10), async {
        loop {
            let snapshot = upgraded.text_snapshot().await.unwrap();
            if snapshot["connected"] == true && snapshot["commands"][0]["state"] == "confirmed" {
                break;
            }
            tokio::time::sleep(Duration::from_millis(10)).await;
        }
    })
    .await
    .unwrap();
    let page = upgraded
        .text_read("history".into(), "c1".into(), None, None, Some(10))
        .await
        .unwrap();
    let entries = page["entries"].as_array().unwrap();
    assert_eq!(entries.len(), 2);
    assert_eq!(entries[0]["trigger"]["kind"], "programmatic");
    assert_eq!(entries[0]["trigger"]["event_kind"], "work_result");
    assert_eq!(entries[1]["trigger"]["event_kind"], "work_failure");
    assert_eq!(entries[1]["reply"]["text"], "Не удалось подготовить проверенный отчёт.");
    assert!(
        entries
            .iter()
            .all(|entry| entry["trigger"].get("accepted_result_ref").is_none())
    );
    let get = upgraded
        .text_read("get".into(), "c1".into(), Some("failure-turn".into()), None, None)
        .await
        .unwrap();
    assert_eq!(get["entries"][0], entries[1]);
    assert!(
        upgraded
            .text_read("history".into(), "unconfigured".into(), None, None, Some(10))
            .await
            .is_err()
    );
    let after = Store::read_snapshot(&config.data_dir.join("text")).unwrap();
    assert_eq!(after[0].local_id, before[0].local_id);
    assert_eq!(after[0].mutation, before[0].mutation);
    assert_eq!(after[0].intent_sha256, before[0].intent_sha256);
    let stats = gateway.stats();
    assert_eq!(stats["submits"].as_array().unwrap().len(), 1);
    assert_eq!(
        stats["submits"][0]["input_id"],
        serde_json::to_value(&before[0].mutation).unwrap()["input_id"]
    );
    drop(upgraded);
    text_lease_released(&config).await;
}

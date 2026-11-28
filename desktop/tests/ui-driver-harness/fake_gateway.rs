use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::Value;
use tokio::sync::watch;
use tokio_tungstenite::tungstenite::handshake::server::{Callback, Request, Response};
use tokio_tungstenite::tungstenite::protocol::Message;

use crate::ui::config::UiConfig;

pub const TOKEN: &str = "test-token";
pub const SERVER_ID: &str = "gateway-test";

pub fn init_crypto() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let _ = rustls::crypto::ring::default_provider().install_default();
    });
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CommandBehavior {
    Commit,

    CommitThenCut,

    CutBeforeResponse,

    ServiceError,

    WrongReceipt,

    StaleRevision,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RecoveryBehavior {
    Known,

    NotRecorded,
}

pub const RECOVERY_QUERY: &str = "request";

struct Shared {
    catalog_revision: String,

    queries: HashMap<String, Value>,

    writer_calls: Vec<String>,

    receipts: HashMap<String, Value>,
    next_revision: u64,

    hold_responses: watch::Receiver<bool>,
}

impl Shared {
    fn bump_revision(&mut self) -> String {
        self.next_revision += 1;
        let revision = format!("r{}", self.next_revision);
        self.catalog_revision = revision.clone();
        revision
    }
}

pub struct Gateway {
    pub config: UiConfig,
    pub config_path: PathBuf,
    pub fingerprint: String,
    shared: Arc<Mutex<Shared>>,
    hold_tx: watch::Sender<bool>,
    pub port: u16,
    state_dir: PathBuf,
}

pub struct CatalogFixture {
    pub command_instances: Vec<String>,

    pub query_instances: Vec<String>,
}

impl CatalogFixture {
    pub fn base() -> CatalogFixture {
        CatalogFixture {
            command_instances: vec!["formatter_a".into(), "formatter_b".into()],
            query_instances: vec!["ui_fixtures".into()],
        }
    }

    fn catalog_value(&self, revision: &str) -> Value {
        let mut settings = Vec::new();
        let mut commands = Vec::new();
        let mut definitions = Vec::new();
        for id in &self.command_instances {
            settings.push(json_entry(id));
            commands.push(serde_json::json!({
                "instance_id": id,
                "local_id": "set_case",
                "payload": {
                    "handler": "set_case",
                    "input_schema": {},
                    "replay": true,
                    "request_query": {"id": RECOVERY_QUERY, "input_schema": {}, "service": "writer"},
                    "requires_resource_revision": true,
                    "title": "set_case",
                },
            }));
            definitions.push(serde_json::json!({
                "instance_id": id,
                "command_id": "set_case",
                "definition_sha256": format!("def-{id}-{revision}"),
            }));
        }
        for id in &self.query_instances {
            settings.push(json_entry(id));
        }
        let mut views = Vec::new();
        for id in self.command_instances.iter().chain(self.query_instances.iter()) {
            views.push(json_entry(id));
        }
        serde_json::json!({
            "ui_api": "1",
            "server_id": SERVER_ID,
            "host_epoch": "epoch-1",
            "catalog_revision": revision,
            "ui_catalog_revision": format!("u{revision}"),
            "instance_ids": self.command_instances.iter().chain(self.query_instances.iter()).collect::<Vec<_>>(),
            "declarations": [],
            "command_definitions": definitions,
            "k_catalog": {
                "views": views,
                "commands": commands,
                "settings": settings,
                "documents": [],
            },
            "ui_queries": [],
            "help_targets": [],
            "diagnostics": [],
        })
    }
}

fn json_entry(instance_id: &str) -> Value {
    serde_json::json!({"instance_id": instance_id, "local_id": format!("entry_{instance_id}")})
}

fn receipt_value(request_id: &str, command_id: &str, input: &Value, before: &str, after: &str, changed: bool) -> Value {
    serde_json::json!({
        "request_id": request_id,
        "command_id": command_id,
        "input": input,
        "before_revision": before,
        "resource_revision": after,
        "changed": changed,
        "result": {"case_text": input.get("case_text").cloned().unwrap_or(Value::Null)},
    })
}

impl Gateway {
    pub fn spawn(state_dir: &Path, data_dir: &Path, fixture: &CatalogFixture) -> Gateway {
        init_crypto();
        std::fs::create_dir_all(state_dir).expect("create state dir");
        std::fs::create_dir_all(data_dir).expect("create data dir");
        let certified = rcgen::generate_simple_self_signed(vec!["localhost".to_string(), "127.0.0.1".into()])
            .expect("self-signed cert");
        let fingerprint = serafima_protocol::pin::fingerprint(certified.cert.der().as_ref());
        let key = rustls::pki_types::PrivateKeyDer::Pkcs8(rustls::pki_types::PrivatePkcs8KeyDer::from(
            certified.signing_key.serialize_der(),
        ));
        let tls = Arc::new(
            rustls::ServerConfig::builder()
                .with_no_client_auth()
                .with_single_cert(vec![certified.cert.der().clone()], key)
                .expect("server cert"),
        );
        let token_path = state_dir.join("token.txt");
        std::fs::write(&token_path, TOKEN).expect("write token file");
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind gateway");
        let port = listener.local_addr().expect("gateway port").port();
        let catalog_revision = String::from("r1");
        let shared = Arc::new(Mutex::new(Shared {
            catalog_revision: catalog_revision.clone(),
            queries: HashMap::new(),
            writer_calls: Vec::new(),
            receipts: HashMap::new(),
            next_revision: 1,
            hold_responses: watch::channel(false).1,
        }));
        let config = UiConfig {
            text_protocol: crate::text::wire::TextProtocol::V1,
            server_id: SERVER_ID.into(),
            url: format!("wss://127.0.0.1:{port}"),
            fingerprint: fingerprint.clone(),
            token_file: token_path,
            data_dir: data_dir.to_path_buf(),
            product_profile_id: "product-profile".into(),
        };
        let (hold_tx, hold_rx) = watch::channel(false);
        shared.lock().unwrap().hold_responses = hold_rx;
        let acceptor = tokio_rustls::TlsAcceptor::from(tls);
        let task_shared = shared.clone();
        let task_fixture = fixture.catalog_value(&catalog_revision);
        std::thread::spawn(move || {
            accept_loop(listener, acceptor, task_shared, task_fixture);
        });
        let config_path = state_dir.join("ui-config.json");
        std::fs::write(
            &config_path,
            serde_json::json!({
                "server_id": config.server_id,
                "url": config.url,
                "fingerprint": config.fingerprint,
                "token_file": config.token_file.display().to_string(),
                "data_dir": config.data_dir.display().to_string(),
                "product_profile_id": config.product_profile_id,
            })
            .to_string(),
        )
        .expect("write ui config");
        let gateway = Gateway {
            config,
            config_path,
            fingerprint,
            shared,
            hold_tx,
            port,
            state_dir: state_dir.to_path_buf(),
        };
        gateway.set_query(
            "progress",
            serde_json::json!({"items": [{"id": "p1", "title": "шаг 1", "done": false}]}),
        );
        gateway.set_query(
            "case",
            serde_json::json!({
                "case_text": "привет мир",
                "resource_revision": "s1",
            }),
        );
        gateway
    }

    pub fn set_query(&self, query_id: &str, result: Value) {
        self.shared.lock().unwrap().queries.insert(query_id.into(), result);
    }

    pub fn bump_catalog(&self) -> String {
        self.shared.lock().unwrap().bump_revision()
    }

    pub fn writer_calls(&self) -> Vec<String> {
        self.shared.lock().unwrap().writer_calls.clone()
    }

    pub fn receipts(&self) -> HashMap<String, Value> {
        self.shared.lock().unwrap().receipts.clone()
    }

    pub fn hold_responses(&self, hold: bool) {
        let _ = self.hold_tx.send(hold);
    }

    pub fn set_command_behavior(&self, behavior: CommandBehavior) {
        *COMMAND_BEHAVIOR.lock().unwrap() = behavior;
    }

    pub fn set_recovery_behavior(&self, behavior: RecoveryBehavior) {
        *RECOVERY_BEHAVIOR.lock().unwrap() = behavior;
    }

    pub fn state_dir(&self) -> &Path {
        &self.state_dir
    }
}

pub static COMMAND_BEHAVIOR: Mutex<CommandBehavior> = Mutex::new(CommandBehavior::Commit);
pub static RECOVERY_BEHAVIOR: Mutex<RecoveryBehavior> = Mutex::new(RecoveryBehavior::Known);

struct ProtocolCallback;

impl Callback for ProtocolCallback {
    fn on_request(
        self,
        request: &Request,
        mut response: Response,
    ) -> Result<Response, tokio_tungstenite::tungstenite::handshake::server::ErrorResponse> {
        let ok = request
            .headers()
            .get("Sec-WebSocket-Protocol")
            .and_then(|v| v.to_str().ok())
            .map(|v| v.split(',').any(|p| p.trim() == "serafima.ui.v1"))
            .unwrap_or(false);
        if ok {
            let name = http::header::HeaderName::from_static("sec-websocket-protocol");
            let value = http::header::HeaderValue::from_static("serafima.ui.v1");
            response.headers_mut().append(name, value);
        }
        Ok(response)
    }
}

fn accept_loop(
    listener: std::net::TcpListener,
    acceptor: tokio_rustls::TlsAcceptor,
    shared: Arc<Mutex<Shared>>,
    catalog: Value,
) {
    listener.set_nonblocking(true).expect("nonblocking");
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .expect("gateway runtime");
    runtime.block_on(async move {
        let local = tokio::net::TcpListener::from_std(listener).expect("async listener");
        let mut set = futures_util::stream::FuturesUnordered::new();
        loop {
            tokio::select! {
                accept = local.accept() => {
                    let Ok((stream, _)) = accept else { continue };
                    let tls = acceptor.clone();
                    let shared = shared.clone();
                    let catalog = catalog.clone();
                    set.push(tokio::spawn(async move {
                        let tls_stream = match tls.accept(stream).await {
                            Ok(s) => s,
                            Err(_) => return,
                        };
                        let ws = tokio_tungstenite::accept_hdr_async_with_config(tls_stream, ProtocolCallback, None)
                            .await
                            .expect("ws accept");
                        let (mut sink, stream) = ws.split();
                        let hello = serde_json::json!({
                            "type": "hello",
                            "protocol": "serafima.ui.v1",
                            "server_id": SERVER_ID,
                            "features": ["catalog.v1"],
                        });
                        if sink.send(Message::Text(hello.to_string().into())).await.is_err() {
                            return;
                        }
                        session(sink, stream, shared, catalog).await;
                    }));
                }
                Some(result) = set.next() => {
                    let _ = result;
                }
            }
        }
    });
}

async fn session(
    mut sink: futures_util::stream::SplitSink<
        tokio_tungstenite::WebSocketStream<tokio_rustls::server::TlsStream<tokio::net::TcpStream>>,
        Message,
    >,
    mut stream: futures_util::stream::SplitStream<
        tokio_tungstenite::WebSocketStream<tokio_rustls::server::TlsStream<tokio::net::TcpStream>>,
    >,
    shared: Arc<Mutex<Shared>>,
    catalog: Value,
) {
    let mut catalog = catalog;
    while let Some(Ok(Message::Text(text))) = stream.next().await {
        let Ok(frame) = serde_json::from_str::<Value>(&text) else {
            return;
        };
        let Some(rpc_id) = frame.get("rpc_id").and_then(Value::as_str).map(str::to_string) else {
            return;
        };
        let op = frame.get("op").and_then(Value::as_str).unwrap_or("").to_string();
        let input = frame.get("input").cloned().unwrap_or(Value::Null);
        let echo = input
            .get("request_id")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        match op.as_str() {
            "catalog.get" => {
                let value = {
                    let state = shared.lock().unwrap();
                    if let Some(obj) = catalog.get_mut("catalog_revision") {
                        *obj = Value::String(state.catalog_revision.clone());
                    }
                    if let Some(obj) = catalog.get_mut("ui_catalog_revision") {
                        *obj = Value::String(format!("u{}", state.catalog_revision));
                    }
                    if let Some(rows) = catalog.get_mut("command_definitions").and_then(Value::as_array_mut) {
                        for row in rows {
                            let id = row.get("instance_id").and_then(Value::as_str).map(str::to_string);
                            if let (Some(id), Some(obj)) = (id, row.as_object_mut()) {
                                obj.insert(
                                    "definition_sha256".into(),
                                    Value::String(format!("def-{id}-{}", state.catalog_revision)),
                                );
                            }
                        }
                    }
                    catalog.clone()
                };
                reply(&mut sink, rpc_id, Ok(value)).await;
            }
            "catalog.query" => {
                let envelope = match envelope_error(&input) {
                    Some(error) => {
                        reply_wrapped(&mut sink, rpc_id, &echo, Err(error)).await;
                        continue;
                    }
                    None => (),
                };
                let query_id = input.get("query_id").and_then(Value::as_str).unwrap_or("").to_string();
                if query_id == RECOVERY_QUERY {
                    let behavior = RECOVERY_BEHAVIOR.lock().unwrap().clone();
                    let answer = {
                        let state = shared.lock().unwrap();
                        if behavior == RecoveryBehavior::Known {
                            let request_id = input
                                .get("input")
                                .and_then(|inner| inner.get("request_id"))
                                .and_then(Value::as_str)
                                .unwrap_or("")
                                .to_string();
                            match state.receipts.get(&request_id) {
                                Some(receipt) => serde_json::json!({"status": "done", "receipt": receipt}),
                                None => serde_json::json!({"status": "not_recorded"}),
                            }
                        } else {
                            serde_json::json!({"status": "not_recorded"})
                        }
                    };
                    reply_wrapped(&mut sink, rpc_id, &echo, Ok(answer)).await;
                    continue;
                }
                let _ = envelope;
                let result = {
                    let state = shared.lock().unwrap();
                    state.queries.get(&query_id).cloned()
                };
                match result {
                    Some(value) => reply_wrapped(&mut sink, rpc_id, &echo, Ok(value)).await,
                    None => {
                        let error = serde_json::json!({"code": "service_error", "message": format!("query '{query_id}' не обслуживается")});
                        reply_wrapped(&mut sink, rpc_id, &echo, Err(error)).await;
                    }
                }
            }
            "catalog.command" => {
                if let Some(error) = envelope_error(&input) {
                    reply_wrapped(&mut sink, rpc_id, &echo, Err(error)).await;
                    continue;
                }
                let inner_input = input.get("input").cloned().unwrap_or(Value::Null);
                {
                    let mut state = shared.lock().unwrap();
                    state.writer_calls.push(format!("command:{input}"));
                }
                let command_id = input
                    .get("command_id")
                    .and_then(Value::as_str)
                    .unwrap_or("set_case")
                    .to_string();
                let before = input
                    .get("expected_resource_revision")
                    .and_then(Value::as_str)
                    .unwrap_or("s1")
                    .to_string();
                let behavior = COMMAND_BEHAVIOR.lock().unwrap().clone();
                match behavior {
                    CommandBehavior::Commit | CommandBehavior::CommitThenCut => {
                        let after = if before == "s1" { "s2" } else { "s3" };
                        let receipt = receipt_value(&echo, &command_id, &inner_input, &before, &after, true);
                        shared.lock().unwrap().receipts.insert(echo.clone(), receipt.clone());
                        shared.lock().unwrap().bump_revision();
                        if behavior == CommandBehavior::CommitThenCut {
                            continue;
                        }
                        wait_release(&shared).await;
                        reply_wrapped(&mut sink, rpc_id, &echo, Ok(receipt)).await;
                    }
                    CommandBehavior::CutBeforeResponse => {
                        wait_release(&shared).await;
                        continue;
                    }
                    CommandBehavior::ServiceError => {
                        let after = if before == "s1" { "s2" } else { "s3" };
                        let receipt = receipt_value(&echo, &command_id, &inner_input, &before, &after, true);
                        shared.lock().unwrap().receipts.insert(echo.clone(), receipt);
                        shared.lock().unwrap().bump_revision();
                        wait_release(&shared).await;
                        let error = serde_json::json!({"code": "service_error", "message": "писатель не подтвердил"});
                        reply_wrapped(&mut sink, rpc_id, &echo, Err(error)).await;
                    }
                    CommandBehavior::WrongReceipt => {
                        let receipt = receipt_value("req-other", &command_id, &inner_input, &before, "s2", true);
                        shared.lock().unwrap().bump_revision();
                        wait_release(&shared).await;
                        reply_wrapped(&mut sink, rpc_id, &echo, Ok(receipt)).await;
                    }
                    CommandBehavior::StaleRevision => {
                        let error =
                            serde_json::json!({"code": "stale_revision", "message": "ресурсная ревизия не актуальна"});
                        reply_wrapped(&mut sink, rpc_id, &echo, Err(error)).await;
                    }
                }
            }
            _ => {
                let error = serde_json::json!({"code": "unknown_op", "message": format!("op '{op}' не обслуживается")});
                reply(&mut sink, rpc_id, Err(error)).await;
            }
        }
    }
}

fn envelope_error(input: &Value) -> Option<Value> {
    let mut missing: Vec<&str> = Vec::new();
    for key in ["request_id", "host_epoch", "catalog_revision", "instance_id"] {
        if input.get(key).and_then(Value::as_str).unwrap_or("").is_empty() {
            missing.push(key);
        }
    }
    if missing.is_empty() {
        return None;
    }
    Some(serde_json::json!({
        "code": "bad_request",
        "message": format!("отсутствуют поля envelope: {}", missing.join(", ")),
    }))
}

async fn wait_release(shared: &Arc<Mutex<Shared>>) {
    loop {
        let mut receiver = shared.lock().unwrap().hold_responses.clone();
        if !*receiver.borrow() {
            return;
        }
        if receiver.changed().await.is_err() {
            return;
        }
    }
}

async fn reply_wrapped(
    sink: &mut futures_util::stream::SplitSink<
        tokio_tungstenite::WebSocketStream<tokio_rustls::server::TlsStream<tokio::net::TcpStream>>,
        Message,
    >,
    rpc_id: String,
    request_id: &str,
    result: Result<Value, serde_json::Value>,
) {
    let payload = match result {
        Ok(value) => serde_json::json!({"request_id": request_id, "result": value}),
        Err(error) => serde_json::json!({"request_id": request_id, "error": error}),
    };
    reply(sink, rpc_id, Ok(payload)).await;
}

async fn reply(
    sink: &mut futures_util::stream::SplitSink<
        tokio_tungstenite::WebSocketStream<tokio_rustls::server::TlsStream<tokio::net::TcpStream>>,
        Message,
    >,
    rpc_id: String,
    result: Result<Value, serde_json::Value>,
) {
    let frame = match result {
        Ok(value) => serde_json::json!({"rpc_id": rpc_id, "ok": true, "result": value}),
        Err(error) => serde_json::json!({"rpc_id": rpc_id, "ok": false, "error": error}),
    };
    let _ = sink.send(Message::Text(frame.to_string().into())).await;
}

pub const CONNECT_WAIT: Duration = Duration::from_secs(3);

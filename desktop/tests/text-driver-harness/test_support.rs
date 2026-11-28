use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{Value, json};
use tokio::net::TcpStream;
use tokio::sync::{Notify, mpsc, watch};
use tokio_rustls::TlsAcceptor;
use tokio_tungstenite::WebSocketStream;
use tokio_tungstenite::tungstenite::handshake::server::{Request, Response};
use tokio_tungstenite::tungstenite::protocol::Message;

use futures_util::{SinkExt, StreamExt};

use crate::text::config::TextConfig;
use crate::text::wire;

pub const TOKEN: &str = "test-token";
const JOURNAL: &str = "gateway-journal.jsonl";
const CONVERSATION: &str = "conv-1";

pub fn init_crypto() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| {
        let _ = rustls::crypto::ring::default_provider().install_default();
    });
}

pub struct Gateway {
    pub config: TextConfig,
    pub fingerprint: String,
    control: mpsc::UnboundedSender<Control>,
    events_rx: mpsc::UnboundedReceiver<Event>,
    join: tokio::task::JoinHandle<()>,
    state_dir: PathBuf,
}

#[derive(Debug, Clone)]
pub enum Event {
    Connected {
        bearer_ok: bool,
        subprotocol: Option<String>,
    },
    Request {
        request_id: String,
        op: String,
        input_id: Option<String>,
        turn_id: Option<String>,
        payload: Value,
    },
    Response {
        request_id: String,
        ok: bool,
        code: Option<String>,
    },
    Disconnected,
    Applied(&'static str),
}

#[derive(Debug)]
pub enum Control {
    HoldSubmits,

    HoldReads,
    ReleaseHolds,
    FailNextSubmit { code: String },
    DropAll,
    HelloServerId { server_id: Option<String> },
    DropSubprotocol,
    SetTurnState { turn_id: String, state: String },
    Shutdown,
}

impl Gateway {
    pub fn spawn(state_dir: &Path, data_dir: &Path) -> Gateway {
        init_crypto();
        std::fs::create_dir_all(state_dir).expect("create state dir");
        std::fs::create_dir_all(data_dir).expect("create data dir");
        let certified = rcgen::generate_simple_self_signed(vec!["localhost".to_string(), "127.0.0.1".into()])
            .expect("self-signed cert");
        let fingerprint = serafima_protocol::pin::fingerprint(certified.cert.der().as_ref());
        let key = rustls::pki_types::PrivateKeyDer::Pkcs8(rustls::pki_types::PrivatePkcs8KeyDer::from(
            certified.signing_key.serialize_der(),
        ));
        let server = rustls::ServerConfig::builder()
            .with_no_client_auth()
            .with_single_cert(vec![certified.cert.der().clone()], key)
            .expect("server cert");
        let acceptor = TlsAcceptor::from(Arc::new(server));
        let token_path = state_dir.join("token.txt");
        std::fs::write(&token_path, TOKEN).expect("write token file");
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind gateway");
        let port = listener.local_addr().expect("gateway port").port();
        let config = TextConfig {
            protocol: crate::text::wire::TextProtocol::V1,
            server_id: "gateway-test".into(),
            url: format!("wss://127.0.0.1:{port}"),
            fingerprint: fingerprint.clone(),
            token_file: token_path,
            data_dir: data_dir.to_path_buf(),
        };
        let (control_tx, control_rx) = mpsc::unbounded_channel();
        let (events_tx, events_rx) = mpsc::unbounded_channel();
        let (hold_submits, _) = watch::channel(false);
        let (hold_reads, _) = watch::channel(false);
        let shared = Arc::new(Shared {
            hold_submits,
            hold_reads,
            release_notify: Notify::new(),
            drop_notify: Notify::new(),
            state: Mutex::new(load_state(state_dir, &config)),
            events: events_tx,
            control: tokio::sync::Mutex::new(control_rx),
        });
        let journal_dir = state_dir.to_path_buf();
        let join = tokio::spawn(async move {
            accept_loop(listener, acceptor, shared, journal_dir).await;
        });
        Gateway {
            config,
            fingerprint,
            control: control_tx,
            events_rx,
            join,
            state_dir: state_dir.to_path_buf(),
        }
    }

    pub fn send(&self, control: Control) {
        self.control.send(control).expect("gateway жив");
    }

    pub async fn wait_control(&mut self, name: &str, timeout: Duration) {
        let deadline = tokio::time::Instant::now() + timeout;
        while let Some(left) = deadline.checked_duration_since(tokio::time::Instant::now()) {
            match self.next_event(left).await {
                Some(Event::Applied(applied)) if applied == name => return,
                Some(_) => continue,
                None => break,
            }
        }
        panic!("control {name} не применён");
    }

    pub async fn next_event(&mut self, timeout: Duration) -> Option<Event> {
        tokio::time::timeout(timeout, self.events_rx.recv())
            .await
            .ok()
            .flatten()
    }

    pub async fn wait_request(&mut self, timeout: Duration, pred: impl Fn(&Event) -> bool) -> Option<Event> {
        let deadline = tokio::time::Instant::now() + timeout;
        loop {
            let Some(event) = self
                .next_event(deadline.saturating_duration_since(tokio::time::Instant::now()))
                .await
            else {
                return None;
            };
            if matches!(event, Event::Connected { .. } | Event::Disconnected) {
                continue;
            }
            if pred(&event) {
                return Some(event);
            }
        }
    }

    pub async fn shutdown(self) {
        let _ = self.control.send(Control::Shutdown);
        let _ = self.join.await;
    }

    pub fn journal_path(&self) -> PathBuf {
        self.state_dir.join(JOURNAL)
    }
}

struct Shared {
    hold_submits: watch::Sender<bool>,
    hold_reads: watch::Sender<bool>,
    release_notify: Notify,
    drop_notify: Notify,
    state: Mutex<GatewayState>,
    events: mpsc::UnboundedSender<Event>,
    control: tokio::sync::Mutex<mpsc::UnboundedReceiver<Control>>,
}

struct GatewayState {
    server_id: String,
    drop_subprotocol: bool,
    fail_next_submit: Option<String>,
    turns: HashMap<String, TurnRecord>,
    next_turn: u64,
    journal: PathBuf,
}

struct TurnRecord {
    conversation_id: String,
    input_id: Option<String>,
    text: String,
    accepted_seq: u64,
    state: String,
    cancel_requested: bool,
}

fn load_state(state_dir: &Path, config: &TextConfig) -> GatewayState {
    let mut turns = HashMap::new();
    let mut next_turn = 0u64;
    let journal = state_dir.join(JOURNAL);
    if let Ok(raw) = std::fs::read_to_string(&journal) {
        for line in raw.lines() {
            let Ok(record) = serde_json::from_str::<Value>(line) else {
                continue;
            };
            match record.get("type").and_then(Value::as_str) {
                Some("admission") => {
                    next_turn = next_turn.max(record["accepted_seq"].as_u64().unwrap_or(0));
                    turns.insert(
                        record["turn_id"].as_str().unwrap_or_default().to_string(),
                        TurnRecord {
                            conversation_id: record["conversation_id"].as_str().unwrap_or_default().into(),
                            input_id: record["input_id"].as_str().map(str::to_string),
                            text: record["text"].as_str().unwrap_or_default().into(),
                            accepted_seq: record["accepted_seq"].as_u64().unwrap_or(0),
                            state: "queued".into(),
                            cancel_requested: false,
                        },
                    );
                }
                Some("turn_state") => {
                    if let Some(turn) = turns.get_mut(record["turn_id"].as_str().unwrap_or_default()) {
                        turn.state = record["state"].as_str().unwrap_or("queued").into();
                    }
                }
                _ => {}
            }
        }
    }
    GatewayState {
        server_id: config.server_id.clone(),
        drop_subprotocol: false,
        fail_next_submit: None,
        turns,
        next_turn,
        journal,
    }
}

fn journal_line(path: &Path, record: &Value) {
    use std::io::Write;
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{record}");
    }
}

async fn accept_loop(listener: std::net::TcpListener, acceptor: TlsAcceptor, shared: Arc<Shared>, state_dir: PathBuf) {
    listener.set_nonblocking(true).expect("nonblocking");
    let listener = tokio::net::TcpListener::from_std(listener).expect("tokio listener");
    let mut connections: Vec<tokio::task::JoinHandle<()>> = Vec::new();
    loop {
        tokio::select! {
            control = async { shared.control.lock().await.recv().await } => match control {
                None | Some(Control::Shutdown) => break,
                Some(control) => apply_control(&shared, control),
            },
            accepted = listener.accept() => {
                let Ok((stream, _)) = accepted else { continue };
                let shared = shared.clone();
                let acceptor = acceptor.clone();
                let state_dir = state_dir.clone();
                connections.push(tokio::spawn(async move {
                    if let Err(e) = handle_connection(stream, acceptor, shared, &state_dir).await {
                        eprintln!("gateway connection: {e}");
                    }
                }));
            }
        }
    }
    drop(listener);
    for handle in connections.drain(..) {
        let _ = handle.await;
    }
}

fn apply_control(shared: &Arc<Shared>, control: Control) {
    let name = match &control {
        Control::HoldSubmits => "hold_submits",
        Control::HoldReads => "hold_reads",
        Control::ReleaseHolds => "release_holds",
        Control::FailNextSubmit { .. } => "fail_next_submit",
        Control::DropAll => "drop_all",
        Control::HelloServerId { .. } => "hello_server_id",
        Control::DropSubprotocol => "drop_subprotocol",
        Control::SetTurnState { .. } => "set_turn_state",
        Control::Shutdown => "shutdown",
    };
    let mut state = shared.state.lock().unwrap();
    match control {
        Control::HoldSubmits => {
            shared.hold_submits.send_replace(true);
        }
        Control::HoldReads => {
            shared.hold_reads.send_replace(true);
        }
        Control::ReleaseHolds => {
            shared.hold_submits.send_replace(false);
            shared.hold_reads.send_replace(false);
            shared.release_notify.notify_waiters();
        }
        Control::FailNextSubmit { code } => state.fail_next_submit = Some(code),
        Control::DropAll => {
            let _ = shared.events.send(Event::Disconnected);
            drop(state);
            shared.drop_notify.notify_waiters();
        }
        Control::HelloServerId { server_id } => {
            state.server_id = server_id.unwrap_or_else(|| "gateway-test".into());
        }
        Control::DropSubprotocol => state.drop_subprotocol = true,
        Control::SetTurnState {
            turn_id,
            state: turn_state,
        } => {
            if let Some(turn) = state.turns.get_mut(&turn_id) {
                turn.state = turn_state.clone();
                journal_line(
                    &state.journal,
                    &json!({ "type": "turn_state", "turn_id": turn_id, "state": turn_state }),
                );
            }
        }
        Control::Shutdown => {}
    }
    let _ = shared.events.send(Event::Applied(name));
}

async fn handle_connection(
    stream: TcpStream,
    acceptor: TlsAcceptor,
    shared: Arc<Shared>,
    _state_dir: &Path,
) -> Result<(), String> {
    let tls_stream = acceptor.accept(stream).await.map_err(|e| format!("tls: {e}"))?;
    let events = shared.events.clone();
    let shared_for_cb = Arc::clone(&shared);
    let callback = move |req: &Request, mut response: Response| {
        let drop_protocol = shared_for_cb.state.lock().unwrap().drop_subprotocol;
        let auth = req
            .headers()
            .get("authorization")
            .and_then(|value| value.to_str().ok())
            .map(str::to_string);
        let protocol = req
            .headers()
            .get("sec-websocket-protocol")
            .and_then(|value| value.to_str().ok())
            .map(str::to_string);
        let bearer_ok = auth.as_deref() == Some(&format!("Bearer {TOKEN}"));
        let _ = events.send(Event::Connected {
            bearer_ok,
            subprotocol: protocol.clone(),
        });
        if !drop_protocol {
            if let Some(protocol) = protocol {
                response
                    .headers_mut()
                    .insert("sec-websocket-protocol", protocol.parse().expect("protocol header"));
            }
        }
        Ok(response)
    };
    let mut ws: WebSocketStream<tokio_rustls::server::TlsStream<TcpStream>> =
        tokio_tungstenite::accept_hdr_async(tls_stream, callback)
            .await
            .map_err(|e| format!("handshake: {e}"))?;
    let hello = {
        let state = shared.state.lock().unwrap();
        json!({
            "type": "hello",
            "protocol": wire::PROTOCOL,
            "server_id": state.server_id,
            "conversations": [{ "conversation_id": CONVERSATION, "title": "Тест" }],
            "default_conversation_id": CONVERSATION,
        })
    };
    ws.send(Message::Text(hello.to_string().into()))
        .await
        .map_err(|e| format!("hello: {e}"))?;
    serve(ws, shared).await
}

async fn serve(
    mut ws: WebSocketStream<tokio_rustls::server::TlsStream<TcpStream>>,
    shared: Arc<Shared>,
) -> Result<(), String> {
    let (out_tx, mut out_rx) = mpsc::unbounded_channel::<Message>();
    loop {
        tokio::select! {
            frame = ws.next() => {
                let frame = match frame {
                    Some(Ok(Message::Text(text))) => text.as_str().to_string(),
                    Some(Ok(Message::Close(_))) | None => return Ok(()),
                    Some(Ok(_)) => continue,
                    Some(Err(e)) => return Err(format!("{e}")),
                };
                let (request_id, response, is_submit, is_read) = build_response(&shared, &frame);
                let _ = shared.events.send(Event::Response {
                    request_id: request_id.clone(),
                    ok: response.get("ok").and_then(Value::as_bool).unwrap_or(false),
                    code: response
                        .get("error")
                        .and_then(|error| error.get("code"))
                        .and_then(Value::as_str)
                        .map(str::to_string),
                });
                let hold = if is_submit {
                    Some(shared.hold_submits.subscribe())
                } else if is_read {
                    Some(shared.hold_reads.subscribe())
                } else {
                    None
                };
                match hold {
                    Some(mut hold) => {

                        let out_tx = out_tx.clone();
                        let shared = Arc::clone(&shared);
                        let response = Message::Text(response.to_string().into());
                        tokio::spawn(async move {
                            while *hold.borrow_and_update() {
                                tokio::select! {
                                    changed = hold.changed() => { if changed.is_err() { return; } }
                                    _ = shared.release_notify.notified() => {}
                                    _ = shared.drop_notify.notified() => return,
                                }
                            }
                            let _ = out_tx.send(response);
                        });
                    }
                    None => {
                        let _ = out_tx.send(Message::Text(response.to_string().into()));
                    }
                }
            }
            Some(message) = out_rx.recv() => {
                ws.send(message).await.map_err(|e| format!("send: {e}"))?;
            }
            _ = shared.drop_notify.notified() => return Ok(()),
        }
    }
}

fn build_response(shared: &Arc<Shared>, frame: &str) -> (String, Value, bool, bool) {
    let mut state = shared.state.lock().unwrap();
    let request: Value = serde_json::from_str(frame).unwrap_or(Value::Null);
    let request_id = request["request_id"].as_str().unwrap_or_default().to_string();
    let op = request["op"].as_str().unwrap_or_default().to_string();
    let input_id = request["input_id"].as_str().map(str::to_string);
    let turn_id = request["turn_id"].as_str().map(str::to_string);
    let _ = shared.events.send(Event::Request {
        request_id: request_id.clone(),
        op: op.clone(),
        input_id,
        turn_id,
        payload: request.clone(),
    });
    let response = match op.as_str() {
        "submit" => submit_response(&mut state, &request),
        "cancel" => cancel_response(&mut state, &request),
        "get" => get_response(&state, &request).map(|entry| ok_frame(&request_id, entry)),
        "history" => history_response(&state, &request).map(|result| ok_frame(&request_id, result)),
        _ => Err(("bad_request".into(), format!("неизвестный op {op}"))),
    };
    let response = match response {
        Ok(value) => value,
        Err((code, message)) => {
            json!({ "request_id": request_id, "ok": false, "error": { "code": code, "message": message } })
        }
    };
    let is_submit = op == "submit";
    let is_read = op == "get" || op == "history";
    (request_id, response, is_submit, is_read)
}

fn ok_frame(request_id: &str, result: Value) -> Value {
    json!({ "request_id": request_id, "ok": true, "result": result })
}

fn submit_response(state: &mut GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let request_id = request["request_id"].as_str().unwrap_or_default().to_string();
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let input_id = request["input_id"].as_str().unwrap_or_default().to_string();
    let requested_mode = request["mode"].as_str().unwrap_or("queued").to_string();
    let target = request
        .get("target_turn_id")
        .and_then(Value::as_str)
        .map(str::to_string);
    if conversation_id != CONVERSATION {
        return Err(("not_found".into(), format!("conversation {conversation_id} неизвестна")));
    }
    if let Some(code) = state.fail_next_submit.take() {
        return Err((code.clone(), format!("провал по сценарию теста: {code}")));
    }

    if let Some((turn_id, accepted_seq)) = state
        .turns
        .iter()
        .find(|(_, turn)| turn.input_id.as_deref() == Some(input_id.as_str()))
        .map(|(turn_id, turn)| (turn_id.clone(), turn.accepted_seq))
    {
        return Ok(ok_frame(
            &request_id,
            admission_receipt(
                &conversation_id,
                &input_id,
                &turn_id,
                accepted_seq,
                &requested_mode,
                target.as_deref(),
            ),
        ));
    }
    state.next_turn += 1;
    let turn_id = format!("t-{}", state.next_turn);
    let accepted_seq = state.next_turn;
    state.turns.insert(
        turn_id.clone(),
        TurnRecord {
            conversation_id: conversation_id.clone(),
            input_id: Some(input_id.clone()),
            text: request["text"].as_str().unwrap_or_default().into(),
            accepted_seq,
            state: "queued".into(),
            cancel_requested: false,
        },
    );
    journal_line(
        &state.journal,
        &json!({
            "type": "admission",
            "conversation_id": conversation_id,
            "input_id": input_id,
            "turn_id": turn_id,
            "accepted_seq": accepted_seq,
            "text": request["text"],
        }),
    );
    let result = if requested_mode == "interrupt" {
        "interrupt_requested"
    } else {
        "queued"
    };
    Ok(ok_frame(
        &request_id,
        admission_receipt(
            &conversation_id,
            &input_id,
            &turn_id,
            accepted_seq,
            &requested_mode,
            target.as_deref(),
        )
        .with_result(result),
    ))
}

fn admission_receipt(
    conversation_id: &str,
    input_id: &str,
    turn_id: &str,
    accepted_seq: u64,
    mode: &str,
    target_turn_id: Option<&str>,
) -> Value {
    let mut receipt = json!({
        "conversation_id": conversation_id,
        "input_id": input_id,
        "turn_id": turn_id,
        "accepted_seq": accepted_seq,
        "requested_mode": mode,
        "effective_mode": mode,
        "result": "queued",
    });
    if let Some(target) = target_turn_id {
        receipt["target_turn_id"] = json!(target);
    }
    receipt
}

trait WithResult {
    fn with_result(self, result: &str) -> Value;
}

impl WithResult for Value {
    fn with_result(mut self, result: &str) -> Value {
        self["result"] = json!(result);
        self
    }
}

fn cancel_response(state: &mut GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let request_id = request["request_id"].as_str().unwrap_or_default().to_string();
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let turn_id = request["turn_id"].as_str().unwrap_or_default().to_string();
    let Some(turn) = state.turns.get_mut(&turn_id) else {
        return Err(("not_found".into(), format!("turn {turn_id} неизвестен")));
    };
    if turn.conversation_id != conversation_id {
        return Err(("bad_request".into(), "conversation не совпадает с turn".into()));
    }
    turn.cancel_requested = true;
    if turn.state == "queued" {
        turn.state = "cancelled".to_string();
    } else if turn.state == "running" {
        turn.state = "interrupted".to_string();
    }
    Ok(ok_frame(
        &request_id,
        json!({
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "state": turn.state,
            "cancel_requested": true,
        }),
    ))
}

fn entry_of(turn_id: &str, turn: &TurnRecord) -> Value {
    json!({
        "conversation_id": turn.conversation_id,
        "turn_id": turn_id,
        "accepted_seq": turn.accepted_seq,
        "execution_seq": if turn.state == "queued" { Value::Null } else { json!(turn.accepted_seq) },
        "state": turn.state,
        "cancel_requested": turn.cancel_requested,
        "trigger": {
            "kind": "user_input",
            "input_id": turn.input_id.clone().unwrap_or_default(),
            "text": turn.text,
        },
        "reply": Value::Null,
        "error": Value::Null,
    })
}

fn get_response(state: &GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let turn_id = request["turn_id"].as_str().unwrap_or_default().to_string();
    match state.turns.get(&turn_id) {
        Some(turn) => Ok(entry_of(&turn_id, turn)),
        None => Err(("not_found".into(), format!("turn {turn_id} неизвестен"))),
    }
}

fn history_response(state: &GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let before_seq = request.get("before_seq").and_then(Value::as_u64);
    let limit = request["limit"].as_u64().unwrap_or(10) as usize;
    let mut matched: Vec<(String, u64)> = state
        .turns
        .iter()
        .filter(|(_, turn)| turn.conversation_id == conversation_id)
        .filter(|(_, turn)| before_seq.is_none_or(|before| turn.accepted_seq < before))
        .map(|(turn_id, turn)| (turn_id.clone(), turn.accepted_seq))
        .collect();
    matched.sort_by_key(|(_, seq)| *seq);

    let next_before_seq = if matched.len() > limit {
        matched.first().map(|(_, seq)| json!(seq))
    } else {
        None
    };
    if matched.len() > limit {
        matched.drain(..matched.len() - limit);
    }
    let items: Vec<Value> = matched
        .iter()
        .map(|(turn_id, _)| entry_of(turn_id, &state.turns[turn_id]))
        .collect();
    Ok(json!({ "entries": items, "next_before_seq": next_before_seq }))
}

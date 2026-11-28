use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::{Value, json};
use tokio::net::TcpStream;
use tokio::sync::{Notify, mpsc, watch};
use tokio_rustls::TlsAcceptor;
use tokio_tungstenite::tungstenite::handshake::server::{Callback, ErrorResponse, Request, Response};
use tokio_tungstenite::tungstenite::protocol::Message;

use crate::ui::config::UiConfig;

pub const TOKEN: &str = "ui-text-token";
pub const SERVER_ID: &str = "ui-gw-local";
pub const TEXT_SERVER_ID: &str = "ui-gw-local";
pub const CONVERSATION_A: &str = "a";
pub const CONVERSATION_B: &str = "b";

pub enum Control {
    HoldResponses,
    ReleaseHolds,

    DropAll,

    TextHelloServerId(Option<String>),

    RejectNextTextOp {
        code: String,
    },
    SetTurnState {
        turn_id: String,
        state: String,
        reply: Option<String>,
    },
    Shutdown,
}

#[derive(Debug, Clone)]
pub enum Event {
    Connected,
    Rpc {
        op: String,
    },
    TextRequest {
        request_id: String,
        op: String,
        input_id: Option<String>,
    },
    TextResponse {
        request_id: String,
        ok: bool,
        code: Option<String>,
    },
    Disconnected,
    Applied(&'static str),
}

struct TurnRecord {
    conversation_id: String,
    input_id: Option<String>,
    text: String,
    accepted_seq: u64,
    state: String,
    cancel_requested: bool,
    reply: Option<String>,
}

struct GatewayState {
    turns: HashMap<String, TurnRecord>,
    next_turn: u64,
}

struct Shared {
    hold: watch::Sender<bool>,

    drop: watch::Sender<bool>,
    state: Mutex<GatewayState>,
    events: mpsc::UnboundedSender<Event>,
    text_hello_server_id: Mutex<Option<String>>,
    reject_next_text_op: Mutex<Option<String>>,

    inflight: Mutex<usize>,
    peak: Mutex<usize>,
}

impl Shared {
    fn frame_in(&self) {
        let mut inflight = self.inflight.lock().unwrap();
        *inflight += 1;
        let mut peak = self.peak.lock().unwrap();
        if *inflight > *peak {
            *peak = *inflight;
        }
    }

    fn frame_out(&self) {
        *self.inflight.lock().unwrap() -= 1;
    }
}

pub struct UiTextGateway {
    pub config: UiConfig,
    shared: Arc<Shared>,
    control: mpsc::UnboundedSender<Control>,
    events_rx: mpsc::UnboundedReceiver<Event>,
    join: tokio::task::JoinHandle<()>,
}

impl UiTextGateway {
    pub fn spawn(state_dir: &Path, data_dir: &Path) -> UiTextGateway {
        crate::fake_gateway::init_crypto();
        std::fs::create_dir_all(state_dir).expect("create state dir");
        std::fs::create_dir_all(data_dir).expect("create data dir");
        let certified =
            rcgen::generate_simple_self_signed(vec!["localhost".into(), "127.0.0.1".into()]).expect("self-signed cert");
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
        let acceptor = TlsAcceptor::from(tls);
        let token_path = state_dir.join("token.txt");
        std::fs::write(&token_path, TOKEN).expect("write token file");
        let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind gateway");
        let port = listener.local_addr().expect("gateway port").port();
        let config = UiConfig {
            text_protocol: crate::text::wire::TextProtocol::V1,
            server_id: SERVER_ID.into(),
            url: format!("wss://127.0.0.1:{port}"),
            fingerprint: fingerprint.clone(),
            token_file: token_path,
            data_dir: data_dir.to_path_buf(),
            product_profile_id: "product-profile".into(),
        };
        let (control_tx, control_rx) = mpsc::unbounded_channel();
        let (events_tx, events_rx) = mpsc::unbounded_channel();
        let (hold_tx, _hold_rx) = watch::channel(false);
        let (drop_tx, _drop_rx) = watch::channel(false);
        let shared = Arc::new(Shared {
            hold: hold_tx,
            drop: drop_tx,
            state: Mutex::new(GatewayState {
                turns: HashMap::new(),
                next_turn: 0,
            }),
            events: events_tx,
            text_hello_server_id: Mutex::new(Some(TEXT_SERVER_ID.into())),
            reject_next_text_op: Mutex::new(None),
            inflight: Mutex::new(0),
            peak: Mutex::new(0),
        });
        let join = tokio::spawn({
            let shared = shared.clone();
            async move {
                accept_loop(listener, acceptor, shared, control_rx).await;
            }
        });
        UiTextGateway {
            config,
            shared,
            control: control_tx,
            events_rx,
            join,
        }
    }

    pub fn send(&self, control: Control) {
        self.control.send(control).expect("gateway жив");
    }

    pub fn peak(&self) -> usize {
        *self.shared.peak.lock().unwrap()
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

    pub async fn wait_event(&mut self, timeout: Duration, pred: impl Fn(&Event) -> bool) -> Event {
        let deadline = tokio::time::Instant::now() + timeout;
        loop {
            let left = deadline.saturating_duration_since(tokio::time::Instant::now());
            let Some(event) = self.next_event(left).await else {
                panic!("событие не пришло за {timeout:?}");
            };
            if pred(&event) {
                return event;
            }
        }
    }

    pub async fn shutdown(self) {
        let _ = self.control.send(Control::Shutdown);
        let _ = self.join.await;
    }
}

async fn accept_loop(
    listener: std::net::TcpListener,
    acceptor: TlsAcceptor,
    shared: Arc<Shared>,
    mut control_rx: mpsc::UnboundedReceiver<Control>,
) {
    listener.set_nonblocking(true).expect("nonblocking");
    let listener = tokio::net::TcpListener::from_std(listener).expect("tokio listener");
    let mut connections = Vec::new();
    loop {
        tokio::select! {
            control = control_rx.recv() => {
                match control {
                    None => break,
                    Some(Control::Shutdown) => {
                        shared.drop.send_replace(true);
                        break;
                    }
                    Some(control) => apply_control(&shared, control),
                }
            }
            accepted = listener.accept() => {
                let Ok((stream, _)) = accepted else { continue };
                let shared = shared.clone();
                let acceptor = acceptor.clone();
                connections.push(tokio::spawn(async move {
                    let _ = handle_connection(stream, acceptor, shared).await;
                }));
            }
        }
    }
    for handle in connections.drain(..) {
        let _ = handle.await;
    }
}

fn apply_control(shared: &Arc<Shared>, control: Control) {
    let name = match &control {
        Control::HoldResponses => "hold_responses",
        Control::ReleaseHolds => "release_holds",
        Control::DropAll => "drop_all",
        Control::TextHelloServerId(_) => "text_hello_server_id",
        Control::RejectNextTextOp { .. } => "reject_next_text_op",
        Control::SetTurnState { .. } => "set_turn_state",
        Control::Shutdown => "shutdown",
    };
    match control {
        Control::HoldResponses => {
            shared.hold.send_replace(true);
        }
        Control::ReleaseHolds => {
            shared.hold.send_replace(false);
        }
        Control::DropAll => {
            let _ = shared.events.send(Event::Disconnected);
            drop(shared.state.lock().unwrap());
            shared.drop.send_replace(true);
        }
        Control::TextHelloServerId(server_id) => {
            *shared.text_hello_server_id.lock().unwrap() = server_id;
        }
        Control::RejectNextTextOp { code } => {
            *shared.reject_next_text_op.lock().unwrap() = Some(code);
        }
        Control::SetTurnState { turn_id, state, reply } => {
            if let Some(turn) = shared.state.lock().unwrap().turns.get_mut(&turn_id) {
                turn.state = state.clone();
                if reply.is_some() {
                    turn.reply = reply;
                }
            }
        }
        Control::Shutdown => {}
    }
    let _ = shared.events.send(Event::Applied(name));
}

struct ProtocolCallback;

impl Callback for ProtocolCallback {
    fn on_request(self, request: &Request, mut response: Response) -> Result<Response, ErrorResponse> {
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

async fn handle_connection(stream: TcpStream, acceptor: TlsAcceptor, shared: Arc<Shared>) -> Result<(), String> {
    let tls_stream = acceptor.accept(stream).await.map_err(|e| format!("tls: {e}"))?;
    let mut ws = tokio_tungstenite::accept_hdr_async(tls_stream, ProtocolCallback)
        .await
        .map_err(|e| format!("handshake: {e}"))?;
    let text_hello_server_id = shared.text_hello_server_id.lock().unwrap().clone();
    let text_hello = match text_hello_server_id {
        None => Value::Null,
        Some(server_id) => json!({
            "type": "hello",
            "protocol": "serafima.text.v1",
            "server_id": server_id,
            "conversations": [
                {"conversation_id": CONVERSATION_A, "title": "Разговор A"},
                {"conversation_id": CONVERSATION_B, "title": "Разговор B"},
            ],
            "default_conversation_id": CONVERSATION_A,
        }),
    };
    let hello = json!({
        "type": "hello",
        "protocol": "serafima.ui.v1",
        "server_id": SERVER_ID,
        "features": ["catalog.v1"],
        "text_hello": text_hello,
    });
    ws.send(Message::Text(hello.to_string().into()))
        .await
        .map_err(|e| format!("hello: {e}"))?;
    let _ = shared.events.send(Event::Connected);
    serve(ws, shared).await
}

async fn serve(
    mut ws: tokio_tungstenite::WebSocketStream<tokio_rustls::server::TlsStream<TcpStream>>,
    shared: Arc<Shared>,
) -> Result<(), String> {
    let (out_tx, mut out_rx) = mpsc::unbounded_channel::<(Message, bool)>();
    let mut drop_rx = shared.drop.subscribe();
    loop {
        tokio::select! {
            frame = ws.next() => {
                match frame {
                    Some(Ok(Message::Text(text))) => {
                        let request: Value = serde_json::from_str(text.as_str()).unwrap_or(Value::Null);
                        let rpc_id = request["rpc_id"].as_str().unwrap_or_default().to_string();
                        let op = request["op"].as_str().unwrap_or_default().to_string();
                        let _ = shared.events.send(Event::Rpc { op: op.clone() });
                        let input = request.get("input").cloned().unwrap_or(Value::Null);
                        let response = build_response(&shared, &rpc_id, &op, input);
                        shared.frame_in();
                        if *shared.hold.borrow() {
                            let out_tx = out_tx.clone();
                            let mut hold = shared.hold.subscribe();
                            tokio::spawn(async move {

                                while *hold.borrow_and_update() {
                                    if hold.changed().await.is_err() {
                                        return;
                                    }
                                }
                                let _ = out_tx.send((Message::Text(response.to_string().into()), true));
                            });
                        } else {
                            let _ = out_tx.send((Message::Text(response.to_string().into()), true));
                        }
                    }
                    Some(Ok(Message::Close(_))) | None => return Ok(()),
                    Some(Ok(_)) => continue,
                    Some(Err(e)) => return Err(format!("{e}")),
                }
            }
            message = out_rx.recv() => {
                let Some((message, counts)) = message else { return Ok(()) };
                ws.send(message).await.map_err(|e| format!("send: {e}"))?;
                if counts {
                    shared.frame_out();
                }
            }
            _ = drop_rx.changed() => return Ok(()),
        }
    }
}

fn build_response(shared: &Arc<Shared>, rpc_id: &str, op: &str, input: Value) -> Value {
    if op == "text" {
        if let Some(code) = shared.reject_next_text_op.lock().unwrap().take() {
            let request_id = input["request_id"].as_str().unwrap_or_default().to_string();
            let _ = shared.events.send(Event::TextRequest {
                request_id: request_id.clone(),
                op: input["op"].as_str().unwrap_or_default().to_string(),
                input_id: input["input_id"].as_str().map(str::to_string),
            });
            let _ = shared.events.send(Event::TextResponse {
                request_id,
                ok: false,
                code: Some(code.clone()),
            });
            return json!({
                "rpc_id": rpc_id,
                "ok": false,
                "error": {"code": code, "message": "отказ text op по сценарию"},
            });
        }
    }
    let response: Result<Value, (String, String)> = match op {
        "catalog.get" => Ok(json!({"catalog": {"revision": "r1", "instances": []}})),
        "catalog.query" => Ok(json!({})),
        "catalog.command" => Ok(json!({"receipt": {"resource_revision": "s1"}})),
        "text" => {
            let request_id = input["request_id"].as_str().unwrap_or_default().to_string();
            let d_op = input["op"].as_str().unwrap_or_default().to_string();
            let input_id = input["input_id"].as_str().map(str::to_string);
            let _ = shared.events.send(Event::TextRequest {
                request_id: request_id.clone(),
                op: d_op.clone(),
                input_id,
            });
            let mut state = shared.state.lock().unwrap();
            let frame = match d_op.as_str() {
                "submit" => submit_response(&mut state, &input),
                "cancel" => cancel_response(&mut state, &input),
                "get" => get_response(&state, &input),
                "history" => history_response(&state, &input),
                other => Err(("bad_request".into(), format!("неизвестный D op {other}"))),
            };

            let (bare, ok, code) = match frame {
                Ok(value) => (value, true, None),
                Err((code, message)) => (Value::Null, false, Some(json!({"code": code, "message": message}))),
            };
            let _ = shared.events.send(Event::TextResponse {
                request_id,
                ok,
                code: code.as_ref().and_then(|e| e["code"].as_str().map(str::to_string)),
            });
            drop(state);
            return match code {
                Some(error) => json!({"rpc_id": rpc_id, "ok": false, "error": error}),
                None => json!({"rpc_id": rpc_id, "ok": true, "result": bare}),
            };
        }
        other => {
            return json!({
                "rpc_id": rpc_id,
                "ok": false,
                "error": {"code": "bad_request", "message": format!("неизвестный op {other}")},
            });
        }
    };
    json!({"rpc_id": rpc_id, "ok": true, "result": response})
}

fn submit_response(state: &mut GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let input_id = request["input_id"].as_str().unwrap_or_default().to_string();
    let mode = request["mode"].as_str().unwrap_or("queued").to_string();
    if conversation_id != CONVERSATION_A && conversation_id != CONVERSATION_B {
        return Err(("not_found".into(), format!("conversation {conversation_id} неизвестна")));
    }

    let dup = std::env::var("UI7_BREAK_DEDUP").is_ok();
    if !dup {
        if let Some((turn_id, accepted_seq)) = state
            .turns
            .iter()
            .find(|(_, turn)| turn.input_id.as_deref() == Some(input_id.as_str()))
            .map(|(turn_id, turn)| (turn_id.clone(), turn.accepted_seq))
        {
            return Ok(receipt(&conversation_id, &input_id, &turn_id, accepted_seq, &mode));
        }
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
            reply: None,
        },
    );
    Ok(receipt(&conversation_id, &input_id, &turn_id, accepted_seq, &mode))
}

fn receipt(conversation_id: &str, input_id: &str, turn_id: &str, accepted_seq: u64, mode: &str) -> Value {
    json!({
        "conversation_id": conversation_id,
        "input_id": input_id,
        "turn_id": turn_id,
        "accepted_seq": accepted_seq,
        "requested_mode": mode,
        "effective_mode": mode,
        "result": "queued",
    })
}

fn cancel_response(state: &mut GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let turn_id = request["turn_id"].as_str().unwrap_or_default().to_string();
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let Some(turn) = state.turns.get_mut(&turn_id) else {
        return Err(("not_found".into(), format!("turn {turn_id} неизвестен")));
    };
    if turn.conversation_id != conversation_id {
        return Err(("bad_request".into(), "conversation не совпадает с turn".into()));
    }
    turn.cancel_requested = true;
    if turn.state == "queued" {
        turn.state = "cancelled".into();
    } else if turn.state == "running" {
        turn.state = "interrupted".into();
    }
    Ok(json!({
        "conversation_id": turn.conversation_id,
        "turn_id": turn_id,
        "state": turn.state,
        "cancel_requested": true,
    }))
}

fn entry_of(turn_id: &str, turn: &TurnRecord) -> Value {
    json!({
        "conversation_id": turn.conversation_id,
        "turn_id": turn_id,
        "accepted_seq": turn.accepted_seq,
        "execution_seq": if turn.state == "queued" { Value::Null } else { json!(turn.accepted_seq) },
        "state": turn.state,
        "cancel_requested": turn.cancel_requested,
        "trigger": {"kind": "user_input", "input_id": turn.input_id.clone().unwrap_or_default(), "text": turn.text},
        "reply": turn.reply.clone().map(|text| json!({"reply_id": format!("reply-{turn_id}"), "text": text, "handoff": "accepted"})).unwrap_or(Value::Null),
        "error": Value::Null,
    })
}

fn get_response(state: &GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let turn_id = request["turn_id"].as_str().unwrap_or_default().to_string();
    state
        .turns
        .get(&turn_id)
        .map(|turn| entry_of(&turn_id, turn))
        .ok_or_else(|| ("not_found".into(), format!("turn {turn_id} неизвестен")))
}

fn history_response(state: &GatewayState, request: &Value) -> Result<Value, (String, String)> {
    let conversation_id = request["conversation_id"].as_str().unwrap_or_default().to_string();
    let limit = request["limit"].as_u64().unwrap_or(10) as usize;
    let mut matched: Vec<(String, u64)> = state
        .turns
        .iter()
        .filter(|(_, turn)| turn.conversation_id == conversation_id)
        .map(|(turn_id, turn)| (turn_id.clone(), turn.accepted_seq))
        .collect();
    matched.sort_by_key(|(_, seq)| *seq);
    matched.truncate(limit);
    let items: Vec<Value> = matched
        .iter()
        .map(|(turn_id, _)| entry_of(turn_id, &state.turns[turn_id]))
        .collect();
    Ok(json!({"entries": items, "next_before_seq": Value::Null}))
}

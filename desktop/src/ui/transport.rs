use std::collections::{HashMap, VecDeque};
use std::sync::Arc;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio::net::TcpStream;
use tokio::sync::{broadcast, mpsc, oneshot};
use tokio_tungstenite::tungstenite;
use tokio_tungstenite::tungstenite::handshake::client::{Request, generate_key};
use tokio_tungstenite::tungstenite::protocol::Message;
use tokio_tungstenite::{Connector, MaybeTlsStream, WebSocketStream};

use super::config::UiConfig;
use super::credential_v2::{WIRE_MUTATE, WIRE_RECEIPT};
use crate::ui::UiError;

pub const PROTOCOL: &str = "serafima.ui.v1";
pub const FEATURE: &str = "catalog.v1";
pub const OP_CATALOG: &str = "catalog.get";
pub const OP_QUERY: &str = "catalog.query";
pub const OP_COMMAND: &str = "catalog.command";
pub const OP_DOCS: &str = "catalog.docs_read";
pub const RPC_TEXT: &str = "text";
pub const RPC_TEXT_DIRECTORY: &str = "text.directory";
pub const RPC_EVENTS_SUBSCRIBE: &str = "events.subscribe";
pub const TEXT_DIRECTORY_FEATURE: &str = "text.directory.v1";
pub const MAX_INFLIGHT: usize = 8;
pub const CATALOG_MAX_BYTES: usize = 8 * 1024 * 1024;
const CREDENTIAL_FRAME_MAX_BYTES: usize = 64 * 1024;
const CONNECT_BUDGET: Duration = Duration::from_secs(15);
pub const RECONNECT_BASE: Duration = Duration::from_secs(2);
pub const RECONNECT_MAX: Duration = Duration::from_secs(30);

pub type Responder = oneshot::Sender<Result<Value, UiError>>;

pub enum WriteSignal {
    Confirmed(oneshot::Sender<()>),
    Credential {
        deadline: tokio::time::Instant,
        attempted: oneshot::Sender<()>,
        required_feature: String,
        required_catalog_revision: Option<String>,
    },
}

pub enum ActorCommand {
    Rpc {
        group: String,
        op: String,
        input: Value,
        respond: Responder,

        write_signal: Option<WriteSignal>,
    },

    #[allow(dead_code)]
    Cancel { rpc_id: u64 },
}

#[derive(Clone)]
pub struct ActorHandle {
    pub commands: mpsc::Sender<ActorCommand>,

    pub connection: broadcast::Sender<ConnectionEvent>,
}

#[derive(Debug, Clone)]
pub enum ConnectionEvent {
    Ready {
        text_hello: Option<Value>,
        directory_refresh_supported: bool,
    },
    ServerEvent {
        topic: String,
        payload: Value,
    },
    Disconnected,
}

struct Inflight {
    respond: Option<Responder>,
    catalog: bool,
}

struct Waiting {
    rpc_id: u64,
    op: String,
    input: Value,
    respond: Responder,
    write_signal: Option<WriteSignal>,
}

struct Dispatcher {
    next_rpc_id: u64,
    permits: usize,
    order: VecDeque<String>,
    waiting: HashMap<String, VecDeque<Waiting>>,
    cancels: VecDeque<u64>,
    inflight: HashMap<String, Inflight>,
    catalog_revision: Option<String>,
}

impl Dispatcher {
    fn new() -> Dispatcher {
        Dispatcher {
            next_rpc_id: 1,
            permits: MAX_INFLIGHT,
            order: VecDeque::new(),
            waiting: HashMap::new(),
            cancels: VecDeque::new(),
            inflight: HashMap::new(),
            catalog_revision: None,
        }
    }

    fn enqueue(
        &mut self,
        group: &str,
        op: &str,
        input: Value,
        respond: Responder,
        write_signal: Option<WriteSignal>,
    ) -> u64 {
        let rpc_id = self.next_rpc_id;
        self.next_rpc_id += 1;
        let queue = self.waiting.entry(group.to_string()).or_default();
        if queue.is_empty() && !self.order.contains(&group.to_string()) {
            self.order.push_back(group.to_string());
        }
        queue.push_back(Waiting {
            rpc_id,
            op: op.to_string(),
            input,
            respond,
            write_signal,
        });
        rpc_id
    }

    fn enqueue_cancel(&mut self, rpc_id: u64) {
        self.cancels.push_back(rpc_id);
    }

    fn pump(&mut self, mut send: impl FnMut(u64, String, Value, Option<WriteSignal>)) {
        while let Some(target) = self.cancels.pop_front() {
            match self.take_waiting(target) {
                Some(w) => {
                    let _ = w
                        .respond
                        .send(Err(UiError::new("cancelled", "rpc отменён до отправки")));
                }
                None => {
                    if let Some(inflight) = self.inflight.get_mut(&target.to_string())
                        && let Some(respond) = inflight.respond.take()
                    {
                        let _ = respond.send(Err(UiError::new("cancelled", "rpc отменён, ответ игнорируется")));
                    }
                }
            }
        }
        while self.permits > 0 {
            let Some(group) = self.take_turn() else { break };
            let Some(w) = self.waiting.get_mut(&group).and_then(|q| q.pop_front()) else {
                continue;
            };
            if matches!(&w.write_signal, Some(WriteSignal::Credential { .. })) && w.respond.is_closed() {
                continue;
            }
            self.inflight.insert(
                w.rpc_id.to_string(),
                Inflight {
                    respond: Some(w.respond),
                    catalog: w.op == OP_CATALOG,
                },
            );
            self.permits -= 1;
            send(w.rpc_id, w.op, w.input, w.write_signal);
        }
    }

    fn begin_credential_write(
        &mut self,
        rpc_id: &str,
        deadline: tokio::time::Instant,
        attempted: oneshot::Sender<()>,
    ) -> bool {
        let waiting = self
            .inflight
            .get(rpc_id)
            .and_then(|inflight| inflight.respond.as_ref())
            .is_some_and(|respond| !respond.is_closed());
        if waiting
            && tokio::time::Instant::now() < deadline
            && attempted.send(()).is_ok()
            && tokio::time::Instant::now() < deadline
        {
            return true;
        }
        self.on_response(
            rpc_id,
            Err(UiError::new("cancelled", "Срок отправки команды подключения истёк")),
        );
        false
    }

    fn on_response(&mut self, rpc_id: &str, result: Result<Value, UiError>) {
        if let Some(inflight) = self.inflight.remove(rpc_id) {
            self.permits = (self.permits + 1).min(MAX_INFLIGHT);
            if inflight.catalog {
                self.catalog_revision = result.as_ref().ok().and_then(catalog_revision).map(str::to_owned);
            }
            if let Some(respond) = inflight.respond {
                let _ = respond.send(result);
            }
        }
    }

    fn disconnect(&mut self, code: &str, reason: &str) {
        let error = UiError::new(code, reason);
        self.catalog_revision = None;
        for (_, inflight) in self.inflight.drain() {
            if let Some(respond) = inflight.respond {
                let _ = respond.send(Err(error.clone()));
            }
        }
        for (_, mut queue) in self.waiting.drain() {
            for w in queue.drain(..) {
                let _ = w.respond.send(Err(error.clone()));
            }
        }
        self.cancels.clear();
        self.order.clear();
        self.permits = MAX_INFLIGHT;
    }

    fn take_waiting(&mut self, rpc_id: u64) -> Option<Waiting> {
        self.waiting.values_mut().find_map(|queue| {
            let pos = queue.iter().position(|w| w.rpc_id == rpc_id)?;
            queue.remove(pos)
        })
    }

    fn take_turn(&mut self) -> Option<String> {
        for _ in 0..self.order.len() {
            let group = self.order.pop_front()?;
            if self.waiting.get(&group).is_some_and(|q| !q.is_empty()) {
                self.order.push_back(group.clone());
                return Some(group);
            }
        }
        None
    }
}

#[derive(Deserialize)]
struct HelloFrame {
    #[serde(rename = "type")]
    kind: String,
    protocol: String,
    server_id: String,
    #[serde(default)]
    features: Vec<String>,
    #[serde(default)]
    text_hello: Option<Value>,
}

fn validate_hello(frame: &str, expected_server_id: &str) -> Result<(), String> {
    let hello: HelloFrame = serde_json::from_str(frame).map_err(|e| format!("hello: {e}"))?;
    if hello.kind != "hello" {
        return Err(format!("hello: первый кадр типа '{}'", hello.kind));
    }
    if hello.protocol != PROTOCOL {
        return Err(format!("hello: протокол '{}' вместо '{PROTOCOL}'", hello.protocol));
    }
    if hello.server_id != expected_server_id {
        return Err(format!(
            "hello: server_id '{}' вместо '{expected_server_id}'",
            hello.server_id
        ));
    }
    if !hello.features.iter().any(|f| f == FEATURE) {
        return Err(format!("hello: нет feature '{FEATURE}'"));
    }
    Ok(())
}

#[derive(Deserialize)]
struct ResponseFrame {
    rpc_id: String,
    ok: bool,
    #[serde(default)]
    result: Option<Value>,
    #[serde(default)]
    error: Option<UiError>,
}

type WsStream = WebSocketStream<MaybeTlsStream<TcpStream>>;

enum ConnectError {
    Transport(String),
    Hello(String),
}

async fn connect(config: &UiConfig) -> Result<(WsStream, HelloFrame), ConnectError> {
    let token = config.read_token().map_err(ConnectError::Transport)?;
    connect_runtime(config, &token, CONNECT_BUDGET).await
}

async fn connect_runtime(
    config: &UiConfig,
    token: &str,
    budget: Duration,
) -> Result<(WsStream, HelloFrame), ConnectError> {
    tokio::time::timeout(budget, connect_with_token(config, token))
        .await
        .map_err(|_| ConnectError::Transport("Срок подключения к серверу истёк".into()))?
}

async fn connect_with_token(config: &UiConfig, token: &str) -> Result<(WsStream, HelloFrame), ConnectError> {
    let tls = serafima_protocol::pin::client_config(&config.fingerprint)
        .map_err(|e| ConnectError::Transport(format!("tls pin: {e}")))?;
    let authority = config.url.trim_start_matches("wss://");
    let authority = authority.split(['/', '?']).next().unwrap_or(authority);
    let request = Request::builder()
        .uri(&config.url)
        .header("Host", authority)
        .header("Connection", "Upgrade")
        .header("Upgrade", "websocket")
        .header("Sec-WebSocket-Version", "13")
        .header("Sec-WebSocket-Key", generate_key())
        .header("Authorization", format!("Bearer {token}"))
        .header("Sec-WebSocket-Protocol", PROTOCOL)
        .body(())
        .map_err(|e| ConnectError::Transport(format!("request: {e}")))?;
    let connector = Connector::Rustls(Arc::new(tls));
    let (mut ws, _) = tokio_tungstenite::connect_async_tls_with_config(request, None, false, Some(connector))
        .await
        .map_err(|e| match &e {
            tungstenite::Error::Protocol(tungstenite::error::ProtocolError::SecWebSocketSubProtocolError(_)) => {
                ConnectError::Hello("сервер не подтвердил подпротокол".into())
            }
            other => ConnectError::Transport(format!("connect: {other}")),
        })?;
    let frame = loop {
        match ws.next().await {
            Some(Ok(Message::Text(text))) => break text.as_str().to_string(),
            Some(Ok(Message::Ping(payload))) => {
                let _ = ws.send(Message::Pong(payload)).await;
            }
            Some(Ok(other)) => {
                return Err(ConnectError::Hello(format!("первый кадр {other:?} не hello")));
            }
            Some(Err(e)) => return Err(ConnectError::Transport(format!("hello: {e}"))),
            None => return Err(ConnectError::Transport("соединение закрыто до hello".into())),
        }
    };
    validate_hello(&frame, &config.server_id).map_err(ConnectError::Hello)?;
    let hello: HelloFrame = serde_json::from_str(&frame).map_err(|e| ConnectError::Hello(format!("hello: {e}")))?;
    Ok((ws, hello))
}

pub async fn check_connection(
    config: &UiConfig,
    token: &str,
    required_instances: &[String],
    requires_text: bool,
) -> Result<(), UiError> {
    let incompatible = || UiError::new("unsupported_server", "Сервер не поддерживает эту версию Серафимы");
    let check = async {
        let (mut ws, hello) = connect_with_token(config, token).await.map_err(|error| match error {
            ConnectError::Hello(_) => incompatible(),
            ConnectError::Transport(_) => UiError::new(
                "connection_failed",
                "Не удалось подключиться. Проверь данные сервера и ключ доступа",
            ),
        })?;
        if requires_text && !valid_text_hello(&hello, config) {
            return Err(incompatible());
        }
        if !requires_text || !required_instances.is_empty() {
            let rpc_id = "connection-preflight";
            ws.send(Message::Text(
                json!({"rpc_id":rpc_id,"op":OP_CATALOG,"input":{}}).to_string().into(),
            ))
            .await
            .map_err(|_| incompatible())?;
            let catalog = loop {
                match ws.next().await {
                    Some(Ok(Message::Text(raw))) if raw.len() <= CATALOG_MAX_BYTES => {
                        let frame: Value = serde_json::from_str(&raw).map_err(|_| incompatible())?;
                        if frame.get("rpc_id").and_then(Value::as_str) != Some(rpc_id) {
                            continue;
                        }
                        if frame.get("ok").and_then(Value::as_bool) != Some(true) {
                            return Err(incompatible());
                        }
                        break frame.get("result").cloned().ok_or_else(incompatible)?;
                    }
                    Some(Ok(Message::Ping(payload))) => {
                        ws.send(Message::Pong(payload)).await.map_err(|_| incompatible())?;
                    }
                    _ => return Err(incompatible()),
                }
            };
            let instances = catalog
                .get("instance_ids")
                .and_then(Value::as_array)
                .ok_or_else(incompatible)?;
            if catalog.get("server_id").and_then(Value::as_str) != Some(config.server_id.as_str())
                || !required_instances
                    .iter()
                    .all(|id| instances.iter().any(|value| value.as_str() == Some(id.as_str())))
            {
                return Err(incompatible());
            }
        }
        let _ = ws.close(None).await;
        Ok(())
    };
    tokio::time::timeout(CONNECT_BUDGET, check).await.map_err(|_| {
        UiError::new(
            "connection_failed",
            "Сервер не ответил. Проверь подключение и попробуй ещё раз",
        )
    })?
}

pub fn spawn(config: UiConfig) -> ActorHandle {
    let (commands, requests) = mpsc::channel::<ActorCommand>(64);
    let (connection, _) = broadcast::channel(64);
    tauri::async_runtime::spawn(run(config, requests, connection.clone()));
    ActorHandle { commands, connection }
}

fn valid_text_hello(hello: &HelloFrame, config: &UiConfig) -> bool {
    hello
        .text_hello
        .as_ref()
        .and_then(|value| serde_json::to_string(value).ok())
        .is_some_and(|frame| {
            crate::text::wire::Hello::parse_with_protocol(&frame, &config.server_id, config.text_protocol).is_ok()
        })
}

async fn run(
    config: UiConfig,
    mut requests: mpsc::Receiver<ActorCommand>,
    connection: broadcast::Sender<ConnectionEvent>,
) {
    let mut dispatcher = Dispatcher::new();
    let mut ws: Option<WsStream> = None;
    let mut text_ready = false;
    let mut directory_ready = false;
    let mut credential_features = Vec::new();
    let mut backoff = RECONNECT_BASE;
    let mut reconnect_at: Option<tokio::time::Instant> = Some(tokio::time::Instant::now());
    loop {
        tokio::select! {
            command = requests.recv() => {
                let Some(command) = command else { return };
                match command {
                    ActorCommand::Rpc { group, op, input, respond, write_signal } => {
                        if op == RPC_TEXT_DIRECTORY && (!directory_ready || ws.is_none()) {
                            let code = if ws.is_some() { "unsupported" } else { "disconnected" };
                            let _ = respond.send(Err(UiError::new(code, "Каталог разговоров недоступен")));
                            continue;
                        }
                        if op == RPC_TEXT && !text_ready {
                            let _ = respond.send(Err(UiError::new("hello_rejected", "текстовый протокол не подтверждён")));
                            continue;
                        }
                        let v2 = matches!(op.as_str(), WIRE_MUTATE | WIRE_RECEIPT);
                        let v1 = super::credentials::is_operation(&op);
                        let required_feature = match &write_signal {
                            Some(WriteSignal::Credential {
                                required_feature, required_catalog_revision, ..
                            }) if (v1 && required_feature == super::credentials::FEATURE && required_catalog_revision.is_none())
                                || (v2 && required_feature.starts_with("credential.v2.") && required_catalog_revision.is_some()) => {
                                    Some(required_feature)
                                }
                            _ => None,
                        };
                        if (v1 || v2) != required_feature.is_some()
                            || (!v1 && !v2 && matches!(&write_signal, Some(WriteSignal::Credential { .. }))) {
                            let _ = respond.send(Err(UiError::new("unsupported", "Канал подключения недоступен")));
                            continue;
                        }
                        if let Some(required_feature) = required_feature {
                            if respond.is_closed() {
                                continue;
                            }
                            if ws.is_none() || !credential_features.contains(required_feature) {
                                let code = if ws.is_some() { "unsupported" } else { "disconnected" };
                                let _ = respond.send(Err(UiError::new(code, "Канал подключения недоступен")));
                                continue;
                            }
                        }
                        dispatcher.enqueue(&group, &op, input, respond, write_signal);
                    }
                    ActorCommand::Cancel { rpc_id } => dispatcher.enqueue_cancel(rpc_id),
                }
            }
            incoming = async {
                match ws.as_mut() {
                    Some(stream) => stream.next().await,
                    None => std::future::pending().await,
                }
            } => {
                match incoming {
                    None | Some(Err(_)) | Some(Ok(Message::Close(_))) => {
                        text_ready = false;
                        directory_ready = false;
                        credential_features.clear();
                        dispatcher.disconnect("disconnected", "соединение закрыто");
                        ws = None;
                        let _ = connection.send(ConnectionEvent::Disconnected);
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Some(Ok(Message::Ping(payload))) => {
                        if let Some(stream) = ws.as_mut()
                            && stream.send(Message::Pong(payload)).await.is_err() {
                                text_ready = false;
                        directory_ready = false;
                                credential_features.clear();
                                dispatcher.disconnect("disconnected", "запись pong не подтверждена");
                                ws = None;
                                let _ = connection.send(ConnectionEvent::Disconnected);
                                schedule_reconnect(&mut reconnect_at, &mut backoff);
                        }
                    }
                    Some(Ok(Message::Text(text))) => {
                        let frame = text.as_str();
                        if let Ok(raw) = serde_json::from_str::<Value>(frame)
                            && raw.get("type").and_then(Value::as_str) == Some("event")
                            && let Some(topic) = raw.get("topic").and_then(Value::as_str)
                            && let Some(payload) = raw.get("payload")
                        {
                            let _ = connection.send(ConnectionEvent::ServerEvent {
                                topic: topic.to_string(),
                                payload: payload.clone(),
                            });
                            continue;
                        }
                        match serde_json::from_str::<ResponseFrame>(frame) {
                            Ok(response) => {
                                let result = if response.ok {
                                    response.result.ok_or_else(|| UiError::new("bad_response", "ok без result"))
                                } else {
                                    Err(response.error.unwrap_or_else(|| UiError::new("bad_response", "ошибка без кода")))
                                };
                                dispatcher.on_response(&response.rpc_id, result);
                            }
                            Err(e) => {
                                text_ready = false;
                        directory_ready = false;
                                credential_features.clear();
                                dispatcher.disconnect("bad_frame", &format!("кадр не разобран: {e}"));
                                ws = None;
                                let _ = connection.send(ConnectionEvent::Disconnected);
                                schedule_reconnect(&mut reconnect_at, &mut backoff);
                            }
                        }
                    }
                    Some(Ok(_)) => {}
                }
            }
            _ = async {
                match reconnect_at {
                    Some(when) => tokio::time::sleep_until(when).await,
                    None => std::future::pending().await,
                }
            } => {
                reconnect_at = None;
                text_ready = false;
                        directory_ready = false;
                credential_features.clear();
                match connect(&config).await {
                    Ok((stream, hello)) => {
                        backoff = RECONNECT_BASE;
                        ws = Some(stream);
                        text_ready = valid_text_hello(&hello, &config);
                        directory_ready = text_ready && hello.features.iter().any(|feature| feature == TEXT_DIRECTORY_FEATURE);
                        credential_features = hello.features;
                        let _ = connection.send(ConnectionEvent::Ready { text_hello: hello.text_hello, directory_refresh_supported: directory_ready });
                    }
                    Err(ConnectError::Hello(reason)) => {

                        dispatcher.disconnect("hello_rejected", &reason);
                        let _ = connection.send(ConnectionEvent::Disconnected);
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Err(ConnectError::Transport(reason)) => {
                        dispatcher.disconnect("disconnected", &reason);
                        let _ = connection.send(ConnectionEvent::Disconnected);
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                }
            }
        }
        if let Err(reason) = dispatch_ready(&mut dispatcher, &mut ws).await {
            text_ready = false;
            directory_ready = false;
            credential_features.clear();
            dispatcher.disconnect("disconnected", &reason);
            ws = None;
            let _ = connection.send(ConnectionEvent::Disconnected);
            schedule_reconnect(&mut reconnect_at, &mut backoff);
        }
    }
}

async fn dispatch_ready<S>(dispatcher: &mut Dispatcher, ws: &mut Option<S>) -> Result<(), String>
where
    S: futures_util::Sink<Message> + Unpin,
    S::Error: std::fmt::Display,
{
    let Some(stream) = ws.as_mut() else { return Ok(()) };
    loop {
        let mut frames = Vec::new();
        dispatcher.pump(|rpc_id, op, input, write| frames.push((rpc_id, op, input, write)));
        if frames.is_empty() {
            return Ok(());
        }
        for (rpc_id, op, input, write) in frames {
            let rpc_id = rpc_id.to_string();
            let frame = json!({"rpc_id": rpc_id, "op": op, "input": input}).to_string();
            if let Some(WriteSignal::Credential {
                deadline,
                attempted,
                required_catalog_revision,
                ..
            }) = write
            {
                if required_catalog_revision.is_some() && required_catalog_revision != dispatcher.catalog_revision {
                    dispatcher.on_response(
                        &rpc_id,
                        Err(UiError::new("stale_catalog", "Обнови каталог подключений")),
                    );
                    continue;
                }
                if frame.len() > CREDENTIAL_FRAME_MAX_BYTES {
                    dispatcher.on_response(&rpc_id, Err(UiError::new("bad_request", "Проверь данные подключения")));
                    continue;
                }
                if !dispatcher.begin_credential_write(&rpc_id, deadline, attempted) {
                    continue;
                }
                if !matches!(
                    tokio::time::timeout_at(deadline, stream.send(Message::Text(frame.into()))).await,
                    Ok(Ok(()))
                ) {
                    return Err("Не удалось подтвердить отправку команды подключения".into());
                }
            } else {
                stream
                    .send(Message::Text(frame.into()))
                    .await
                    .map_err(|e| format!("запись UI не подтверждена: {e}"))?;
                if let Some(WriteSignal::Confirmed(written)) = write {
                    let _ = written.send(());
                }
            }
        }
    }
}

pub(super) fn finish_credential_attempt(attempted: &mut oneshot::Receiver<()>) -> bool {
    // Cancel unsent permission before reading an already accepted marker.
    attempted.close();
    attempted.try_recv().is_ok()
}

pub fn catalog_revision(value: &Value) -> Option<&str> {
    value
        .get("catalog_revision")
        .or_else(|| value.get("revision"))
        .and_then(Value::as_str)
}

pub fn unwrap_response(value: &Value) -> Result<Value, UiError> {
    let Some(obj) = value.as_object() else {
        return Err(UiError::new("bad_response", "ответ не объект"));
    };
    if obj.len() == 2 && obj.contains_key("request_id") {
        if let Some(error) = obj.get("error") {
            let code = error.get("code").and_then(Value::as_str).unwrap_or("failed");
            let message = error.get("message").and_then(Value::as_str).unwrap_or("без сообщения");
            return Err(UiError::new(code, message));
        }
        if let Some(result) = obj.get("result") {
            return Ok(result.clone());
        }
    }
    Ok(value.clone())
}

fn schedule_reconnect(reconnect_at: &mut Option<tokio::time::Instant>, backoff: &mut Duration) {
    *reconnect_at = Some(tokio::time::Instant::now() + *backoff);
    *backoff = (*backoff * 2).min(RECONNECT_MAX);
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Recorded {
        dispatcher: Dispatcher,
        sent: Vec<(u64, String)>,
    }

    impl Recorded {
        fn new() -> Recorded {
            Recorded {
                dispatcher: Dispatcher::new(),
                sent: Vec::new(),
            }
        }

        fn enqueue(&mut self, group: &str, op: &str) -> u64 {
            let (tx, _) = oneshot::channel();
            self.dispatcher.enqueue(group, op, json!({}), tx, None)
        }

        fn pump(&mut self) {
            let mut sent = Vec::new();
            self.dispatcher.pump(|rpc_id, op, _, _| sent.push((rpc_id, op)));
            self.sent.extend(sent);
        }
    }

    #[test]
    fn at_most_eight_inflight_and_enqueue_is_not_send() {
        let mut r = Recorded::new();
        let ids: Vec<u64> = (0..10).map(|i| r.enqueue(&format!("g{}", i % 3), OP_QUERY)).collect();
        r.pump();
        assert_eq!(r.sent.len(), MAX_INFLIGHT);
        let before = r.sent.len();
        r.pump();
        assert_eq!(r.sent.len(), before, "постановка без permit не выдаёт send");
        r.dispatcher.on_response(&ids[0].to_string(), Ok(json!({})));
        r.pump();
        assert_eq!(r.sent.len(), before + 1);
        assert_eq!(r.dispatcher.inflight.len(), MAX_INFLIGHT);
    }

    #[test]
    fn round_robin_between_waiting_groups() {
        let mut r = Recorded::new();
        let mut group_of: HashMap<u64, &str> = HashMap::new();
        for group in ["a", "b"] {
            for _ in 0..4 {
                let id = r.enqueue(group, OP_QUERY);
                group_of.insert(id, group);
            }
        }
        r.pump();
        let groups: Vec<&str> = r.sent.iter().map(|(id, _)| group_of[id]).collect();
        assert_eq!(groups, vec!["a", "b", "a", "b", "a", "b", "a", "b"]);
    }

    #[test]
    fn cancel_is_local_only_waiting_and_inflight() {
        let mut r = Recorded::new();
        for _ in 0..8 {
            r.enqueue("a", OP_QUERY);
        }
        let inflight_b = r.enqueue("b", OP_QUERY);
        r.pump();
        assert_eq!(r.sent.len(), 8);
        assert!(
            r.dispatcher.inflight.contains_key(&inflight_b.to_string()),
            "round-robin отправил и из группы b"
        );

        let waiting_b = r.enqueue("b", OP_QUERY);
        r.dispatcher.enqueue_cancel(waiting_b);
        r.pump();
        assert!(!r.dispatcher.inflight.contains_key(&waiting_b.to_string()));
        assert!(
            !r.sent.iter().any(|(_, op)| op == "cancel"),
            "отмена ожидающего не отправляет wire-кадр"
        );

        r.dispatcher.enqueue_cancel(inflight_b);
        r.pump();

        assert!(!r.sent.iter().any(|(_, op)| op == "cancel"), "отмена не ходит по wire");
        assert_eq!(r.sent.len(), 8, "local cancel must not complete the physical RPC");
        r.dispatcher.on_response(&inflight_b.to_string(), Ok(json!({})));
        r.pump();
        assert_eq!(r.sent.len(), 9, "physical response returns the permit");
    }

    #[test]
    fn unwrap_response_shapes() {
        let wrapped = json!({"request_id": "r1", "result": {"case": "upper"}});
        assert_eq!(unwrap_response(&wrapped).unwrap(), json!({"case": "upper"}));
        let refused =
            json!({"request_id": null, "error": {"code": "bad_request", "message": "нет полей", "details": {}}});
        let error = unwrap_response(&refused).unwrap_err();
        assert_eq!(error.code, "bad_request");
        assert_eq!(error.message, "нет полей");

        let catalog = json!({"catalog_revision": "r1", "host_epoch": "e1"});
        assert_eq!(unwrap_response(&catalog).unwrap(), catalog);
        let receipt = json!({"request_id": "r1", "command_id": "set_case", "input": {}, "before_revision": "s1", "resource_revision": "s2", "changed": true, "result": {"ok": true}});
        assert_eq!(unwrap_response(&receipt).unwrap(), receipt);
    }

    #[test]
    fn disconnect_fails_everyone_and_releases_permits() {
        let mut r = Recorded::new();
        let mut receivers = Vec::new();
        for _ in 0..10 {
            let (tx, rx) = oneshot::channel();
            r.dispatcher.enqueue("g", OP_QUERY, json!({}), tx, None);
            receivers.push(rx);
        }
        r.pump();
        r.dispatcher.disconnect("disconnected", "тест");
        assert!(r.dispatcher.inflight.is_empty());
        assert_eq!(r.dispatcher.permits, MAX_INFLIGHT);
        for mut rx in receivers {
            assert!(matches!(rx.try_recv(), Ok(Err(_))));
        }
        r.enqueue("g", OP_QUERY);
        let before = r.sent.len();
        r.pump();
        assert_eq!(r.sent.len(), before + 1, "после disconnect отправка возобновляется");
    }

    #[tokio::test]
    async fn credential_write_failure_is_reported_as_unknown() {
        let mut dispatcher = Dispatcher::new();
        let (respond, response) = oneshot::channel();
        let (attempted, mut written) = oneshot::channel();
        dispatcher.enqueue(
            "owner",
            super::super::credentials::REPLACE,
            json!({"token": "fixture-only"}),
            respond,
            Some(WriteSignal::Credential {
                deadline: tokio::time::Instant::now() + Duration::from_secs(1),
                attempted,
                required_feature: super::super::credentials::FEATURE.to_owned(),
                required_catalog_revision: None,
            }),
        );
        let mut stream = Some(Box::pin(futures_util::sink::unfold((), |(), _: Message| async {
            Err::<(), _>("fixture write could have delivered bytes")
        })));
        let error = dispatch_ready(&mut dispatcher, &mut stream).await.unwrap_err();
        dispatcher.disconnect("disconnected", &error);
        let error = response.await.unwrap().unwrap_err();
        let user_error = super::super::credentials::safe_error(error, written.try_recv().is_ok());
        assert_eq!(user_error.code, "outcome_unknown");
        assert_eq!(dispatcher.permits, MAX_INFLIGHT);
    }

    #[tokio::test]
    async fn credential_cancelled_while_previous_frame_writes_is_not_sent() {
        let mut dispatcher = Dispatcher::new();
        let (query, _query_response) = oneshot::channel();
        dispatcher.enqueue("owner", OP_QUERY, json!({}), query, None);
        let (respond, response) = oneshot::channel();
        let (attempted, mut written) = oneshot::channel();
        let credential_id = dispatcher.enqueue(
            "owner",
            super::super::credentials::REPLACE,
            json!({"token": "fixture-only"}),
            respond,
            Some(WriteSignal::Credential {
                deadline: tokio::time::Instant::now() + Duration::from_secs(1),
                attempted,
                required_feature: super::super::credentials::FEATURE.to_owned(),
                required_catalog_revision: None,
            }),
        );
        let writes = std::cell::RefCell::new(Vec::new());
        let mut stream = Some(Box::pin(futures_util::sink::unfold(
            Some(response),
            |mut response, message: Message| {
                writes.borrow_mut().push(message.into_text().unwrap());
                drop(response.take());
                async move { Ok::<_, &'static str>(response) }
            },
        )));
        dispatch_ready(&mut dispatcher, &mut stream).await.unwrap();
        assert_eq!(writes.borrow().len(), 1);
        assert!(written.try_recv().is_err());
        assert!(!dispatcher.inflight.contains_key(&credential_id.to_string()));
        assert_eq!(dispatcher.permits, MAX_INFLIGHT - 1);
    }

    #[tokio::test]
    async fn expired_credentials_release_their_slots_without_waiting_for_new_activity() {
        let mut dispatcher = Dispatcher::new();
        let mut pending = Vec::new();
        for _ in 0..MAX_INFLIGHT {
            let (respond, response) = oneshot::channel();
            let (attempted, write_attempted) = oneshot::channel();
            dispatcher.enqueue(
                "owner",
                super::super::credentials::REPLACE,
                json!({"token": "fixture-only"}),
                respond,
                Some(WriteSignal::Credential {
                    deadline: tokio::time::Instant::now(),
                    attempted,
                    required_feature: super::super::credentials::FEATURE.to_owned(),
                    required_catalog_revision: None,
                }),
            );
            pending.push((response, write_attempted));
        }
        let (query, _query_response) = oneshot::channel();
        dispatcher.enqueue("owner", OP_QUERY, json!({}), query, None);
        let frames = std::cell::RefCell::new(Vec::new());
        let mut stream = Some(Box::pin(futures_util::sink::unfold((), |(), message: Message| {
            frames.borrow_mut().push(message.into_text().unwrap());
            async { Ok::<_, &'static str>(()) }
        })));
        dispatch_ready(&mut dispatcher, &mut stream).await.unwrap();
        for (response, mut write_attempted) in pending {
            assert_eq!(response.await.unwrap().unwrap_err().code, "cancelled");
            assert!(write_attempted.try_recv().is_err());
        }
        assert_eq!(frames.borrow().len(), 1);
        assert!(!frames.borrow()[0].contains("fixture-only"));
        assert_eq!(dispatcher.permits, MAX_INFLIGHT - 1);
    }

    #[tokio::test]
    async fn v2_requires_current_connection_catalog_and_checks_wire_size_before_write() {
        let mut dispatcher = Dispatcher::new();
        let (catalog, _) = oneshot::channel();
        let rpc_id = dispatcher.enqueue("catalog", OP_CATALOG, json!({}), catalog, None);
        dispatcher.pump(|_, _, _, _| {});
        dispatcher.on_response(&rpc_id.to_string(), Ok(json!({"catalog_revision": "expected"})));
        assert_eq!(dispatcher.catalog_revision.as_deref(), Some("expected"));
        dispatcher.disconnect("disconnected", "fixture reconnect");

        let frames = std::cell::RefCell::new(Vec::new());
        let mut stream = Some(Box::pin(futures_util::sink::unfold((), |(), frame: Message| {
            frames.borrow_mut().push(frame);
            async { Ok::<_, &'static str>(()) }
        })));
        for (catalog, secret, expected_error) in [
            (None, "fixture".to_owned(), "stale_catalog"),
            (Some("newer"), "fixture".to_owned(), "stale_catalog"),
            (Some("expected"), "\u{1}".repeat(16 * 1024), "bad_request"),
        ] {
            if let Some(revision) = catalog {
                let (respond, _) = oneshot::channel();
                let id = dispatcher.enqueue("catalog", OP_CATALOG, json!({}), respond, None);
                dispatcher.pump(|_, _, _, _| {});
                dispatcher.on_response(&id.to_string(), Ok(json!({"catalog_revision": revision})));
            }
            let (respond, response) = oneshot::channel();
            let (attempted, mut written) = oneshot::channel();
            dispatcher.enqueue(
                "owner",
                WIRE_MUTATE,
                json!({"secret": secret}),
                respond,
                Some(WriteSignal::Credential {
                    deadline: tokio::time::Instant::now() + Duration::from_secs(1),
                    attempted,
                    required_feature: format!("credential.v2.{}", "a".repeat(64)),
                    required_catalog_revision: Some("expected".to_owned()),
                }),
            );
            dispatch_ready(&mut dispatcher, &mut stream).await.unwrap();
            assert_eq!(response.await.unwrap().unwrap_err().code, expected_error);
            assert!(written.try_recv().is_err());
            assert_eq!(dispatcher.permits, MAX_INFLIGHT);
        }
        assert!(frames.borrow().is_empty());
    }

    #[test]
    fn finishing_an_unattempted_credential_prevents_late_write_authorization() {
        let (marker, mut attempted) = oneshot::channel();
        assert!(!finish_credential_attempt(&mut attempted));
        assert!(marker.send(()).is_err());

        let (marker, mut attempted) = oneshot::channel();
        marker.send(()).unwrap();
        assert!(finish_credential_attempt(&mut attempted));
    }

    #[tokio::test]
    async fn runtime_connect_times_out_when_a_real_tcp_peer_does_not_finish_tls() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let server = listener.local_addr().unwrap();
        let peer = tokio::spawn(async move {
            let (mut stream, _) = listener.accept().await.unwrap();
            let mut handshake = [0; 1];
            use tokio::io::AsyncReadExt;
            stream.read_exact(&mut handshake).await.unwrap();
            assert_eq!(handshake[0], 0x16, "a TLS handshake was attempted");
            let mut remainder = Vec::new();
            stream.read_to_end(&mut remainder).await.unwrap_or_default();
        });
        let config = UiConfig {
            server_id: "fixture".into(),
            url: format!("wss://{server}/ui/v1/ws"),
            fingerprint: "a".repeat(64),
            token_file: "/fixture-only-unused-token".into(),
            data_dir: "/fixture-only-unused-state".into(),
            product_profile_id: "fixture".into(),
            text_protocol: crate::text::wire::TextProtocol::V2,
        };
        let result = tokio::time::timeout(
            Duration::from_secs(2),
            connect_runtime(&config, "fixture-token", Duration::from_millis(100)),
        )
        .await
        .expect("runtime connect has its own short budget");
        assert!(matches!(result, Err(ConnectError::Transport(reason)) if reason == "Срок подключения к серверу истёк"));
        tokio::time::timeout(Duration::from_secs(1), peer)
            .await
            .unwrap()
            .unwrap();
    }

    #[test]
    fn hello_variants() {
        let good = r#"{"type":"hello","protocol":"serafima.ui.v1","server_id":"srv","features":["catalog.v1"],"text_hello":null}"#;
        assert!(validate_hello(good, "srv").is_ok());
        assert!(validate_hello(good, "other").unwrap_err().contains("server_id"));
        let wrong_proto = good.replace("serafima.ui.v1", "text.v1");
        assert!(validate_hello(&wrong_proto, "srv").unwrap_err().contains("протокол"));
        let no_feature =
            r#"{"type":"hello","protocol":"serafima.ui.v1","server_id":"srv","features":[],"text_hello":null}"#;
        assert!(validate_hello(no_feature, "srv").unwrap_err().contains("feature"));
        let text_hello = r#"{"type":"hello","protocol":"serafima.ui.v1","server_id":"srv","features":["catalog.v1"],"text_hello":{"mode":"chat"}}"#;
        assert!(
            validate_hello(text_hello, "srv").is_ok(),
            "text_hello разрешён: D hello разбирает text adapter"
        );
        assert!(validate_hello("not json", "srv").is_err());
        assert!(
            validate_hello(
                r#"{"type":"welcome","protocol":"serafima.ui.v1","server_id":"srv","features":["catalog.v1"]}"#,
                "srv"
            )
            .unwrap_err()
            .contains("первый кадр")
        );
        assert!(validate_hello(r#"{"type":"welcome"}"#, "srv").is_err());
    }
}

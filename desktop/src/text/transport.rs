use std::sync::Arc;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use tokio::net::TcpStream;
use tokio::sync::{mpsc, oneshot};
use tokio_tungstenite::tungstenite;
use tokio_tungstenite::tungstenite::handshake::client::{Request, generate_key};
use tokio_tungstenite::tungstenite::protocol::Message;
use tokio_tungstenite::{Connector, MaybeTlsStream, WebSocketStream};

use super::config::TextConfig;
use super::wire::Hello;

pub const RECONNECT_BASE: Duration = Duration::from_secs(2);
pub const RECONNECT_MAX: Duration = Duration::from_secs(30);

pub type Ticket = u64;
pub type DirectoryReply = oneshot::Sender<Result<(), String>>;

pub struct TransportRequest {
    pub ticket: Ticket,
    pub frame: String,
}

pub enum TransportCommand {
    Request(TransportRequest),
    RefreshDirectory { reply: DirectoryReply },

    Drop { reason: String },
}

pub enum TransportEvent {
    Ready {
        hello: Hello,
    },
    DirectorySupported,
    DirectoryReady {
        hello: Hello,
        provider_instance_id: String,
        reply: Option<DirectoryReply>,
    },
    DirectoryRejected {
        reason: String,
    },
    Scheduled {
        ticket: Ticket,
    },

    Written {
        ticket: Ticket,
    },
    Frame(String),
    Disconnected {
        reason: String,
    },
    HelloRejected {
        reason: String,
    },
    TextUnsupported,
}

pub struct TransportHandle {
    pub requests: mpsc::Sender<TransportCommand>,
    pub events: mpsc::Receiver<TransportEvent>,
    stop: Option<oneshot::Sender<()>>,
}

impl TransportHandle {
    pub fn new(
        requests: mpsc::Sender<TransportCommand>,
        events: mpsc::Receiver<TransportEvent>,
        stop: Option<oneshot::Sender<()>>,
    ) -> TransportHandle {
        TransportHandle { requests, events, stop }
    }

    pub fn take_stop(&mut self) -> Option<oneshot::Sender<()>> {
        self.stop.take()
    }
}

pub fn spawn(config: TextConfig) -> TransportHandle {
    let (requests_tx, requests_rx) = mpsc::channel(8);
    let (events_tx, events_rx) = mpsc::channel(64);
    let (stop_tx, stop_rx) = oneshot::channel();
    tokio::spawn(serve(config, requests_rx, events_tx, stop_rx));
    TransportHandle::new(requests_tx, events_rx, Some(stop_tx))
}

type WsStream = WebSocketStream<MaybeTlsStream<TcpStream>>;

enum ConnectError {
    Transport(String),
    Identity(String),
}

async fn connect(config: &TextConfig) -> Result<(WsStream, Hello), ConnectError> {
    let token = config
        .read_token()
        .map_err(|e| ConnectError::Transport(format!("token: {e}")))?;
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
        .header("Sec-WebSocket-Protocol", config.protocol.as_str())
        .body(())
        .map_err(|e| ConnectError::Transport(format!("request: {e}")))?;
    let connector = Connector::Rustls(Arc::new(tls));
    let (mut ws, _response) = tokio_tungstenite::connect_async_tls_with_config(request, None, false, Some(connector))
        .await
        .map_err(|e| match &e {
            tungstenite::Error::Protocol(tungstenite::error::ProtocolError::SecWebSocketSubProtocolError(_)) => {
                ConnectError::Identity("сервер не подтвердил подпротокол".into())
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
                let _ = ws.send(Message::Close(None)).await;
                return Err(ConnectError::Identity(format!("первый кадр {other:?} не hello")));
            }
            Some(Err(e)) => return Err(ConnectError::Transport(format!("hello: {e}"))),
            None => return Err(ConnectError::Transport("соединение закрыто до hello".into())),
        }
    };
    let hello =
        Hello::parse_with_protocol(&frame, &config.server_id, config.protocol).map_err(ConnectError::Identity)?;
    Ok((ws, hello))
}

fn schedule_reconnect(reconnect_at: &mut Option<tokio::time::Instant>, backoff: &mut Duration) {
    *reconnect_at = Some(tokio::time::Instant::now() + *backoff);
    *backoff = (*backoff * 2).min(RECONNECT_MAX);
}

fn drain_requests(requests: &mut mpsc::Receiver<TransportCommand>) {
    while requests.try_recv().is_ok() {}
}

pub async fn serve(
    config: TextConfig,
    mut requests: mpsc::Receiver<TransportCommand>,
    events: mpsc::Sender<TransportEvent>,
    mut stop: oneshot::Receiver<()>,
) {
    let mut ws: Option<WsStream> = None;
    let mut backoff = RECONNECT_BASE;
    let mut reconnect_at: Option<tokio::time::Instant> = Some(tokio::time::Instant::now());
    loop {
        tokio::select! {
            _ = &mut stop => break,
            command = requests.recv() => {
                match command {
                    None => break,
                    Some(TransportCommand::RefreshDirectory { reply }) => {
                        let _ = reply.send(Err("Каталог разговоров недоступен в этом подключении".into()));
                    }
                    Some(TransportCommand::Drop { reason }) => {
                        let Some(stream) = ws.as_mut() else { continue };
                        let _ = stream.send(Message::Close(None)).await;
                        ws = None;
                        drain_requests(&mut requests);
                        let _ = events.send(TransportEvent::Disconnected { reason }).await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Some(TransportCommand::Request(request)) => {
                        let Some(stream) = ws.as_mut() else { continue };
                        let _ = events
                            .send(TransportEvent::Scheduled { ticket: request.ticket })
                            .await;
                        match stream.send(Message::Text(request.frame.into())).await {
                            Ok(()) => {
                                let _ = events.send(TransportEvent::Written { ticket: request.ticket }).await;
                            }
                            Err(e) => {
                                let _ = stream.send(Message::Close(None)).await;
                                ws = None;
                                drain_requests(&mut requests);
                                let _ = events
                                    .send(TransportEvent::Disconnected { reason: format!("send: {e}") })
                                    .await;
                                schedule_reconnect(&mut reconnect_at, &mut backoff);
                            }
                        }
                    }
                }
            }
            incoming = async {
                match ws.as_mut() {
                    Some(stream) => stream.next().await,
                    None => std::future::pending().await,
                }
            } => {
                match incoming {
                    None => {
                        if let Some(stream) = ws.as_mut() {
                            let _ = stream.send(Message::Close(None)).await;
                        }
                        ws = None;
                        drain_requests(&mut requests);
                        let _ = events
                            .send(TransportEvent::Disconnected { reason: "соединение закрыто сервером".into() })
                            .await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Some(Err(e)) => {
                        ws = None;
                        drain_requests(&mut requests);
                        let _ = events
                            .send(TransportEvent::Disconnected { reason: format!("{e}") })
                            .await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Some(Ok(Message::Text(text))) => {
                        let _ = events.send(TransportEvent::Frame(text.to_string())).await;
                    }
                    Some(Ok(Message::Ping(payload))) => {
                        if let Some(stream) = ws.as_mut() {
                            let _ = stream.send(Message::Pong(payload)).await;
                        }
                    }
                    Some(Ok(Message::Close(_))) => {
                        ws = None;
                        drain_requests(&mut requests);
                        let _ = events
                            .send(TransportEvent::Disconnected { reason: "close от сервера".into() })
                            .await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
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
                match connect(&config).await {
                    Ok((stream, hello)) => {
                        ws = Some(stream);
                        backoff = RECONNECT_BASE;
                        let _ = events.send(TransportEvent::Ready { hello }).await;
                    }
                    Err(ConnectError::Identity(reason)) => {
                        let _ = events.send(TransportEvent::HelloRejected { reason }).await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                    Err(ConnectError::Transport(reason)) => {
                        let _ = events.send(TransportEvent::Disconnected { reason }).await;
                        schedule_reconnect(&mut reconnect_at, &mut backoff);
                    }
                }
            }
        }
    }
}

use serde_json::{Value, json};
use tokio::sync::{mpsc, oneshot};

use crate::text::config::TextConfig;
use crate::text::transport::{TransportCommand, TransportEvent, TransportHandle, TransportRequest};
use crate::text::wire;
use crate::ui::transport::{ActorCommand, ActorHandle, ConnectionEvent, RPC_TEXT, WriteSignal};

pub fn spawn_ui(config: TextConfig, actor: ActorHandle) -> TransportHandle {
    let (requests_tx, requests_rx) = mpsc::channel(8);
    let (events_tx, events_rx) = mpsc::channel(64);
    let (stop_tx, stop_rx) = oneshot::channel();
    tauri::async_runtime::spawn(serve(config, actor, requests_rx, events_tx, stop_rx));
    TransportHandle::new(requests_tx, events_rx, Some(stop_tx))
}

async fn serve(
    config: TextConfig,
    actor: ActorHandle,
    mut requests: mpsc::Receiver<TransportCommand>,
    events: mpsc::Sender<TransportEvent>,
    mut stop: oneshot::Receiver<()>,
) {
    let mut connection = actor.connection.subscribe();
    let mut hello_ok = false;
    let mut text_unsupported = false;
    let mut ready: Option<wire::Hello> = None;
    let mut directory_supported = false;
    let mut directory_provider: Option<String> = None;
    let mut directory_revision: Option<u64> = None;
    let mut generation = 0_u64;
    let (completed, mut completions) = mpsc::channel(8);
    loop {
        tokio::select! {
            _ = &mut stop => break,
            command = requests.recv() => {
                let Some(command) = command else { break };
                match command {
                    TransportCommand::RefreshDirectory { reply } => {
                        if !hello_ok || !directory_supported {
                            let _ = reply.send(Err("Каталог разговоров недоступен в этом подключении".into()));
                            continue;
                        }
                        let actor = actor.clone();
                        let config = config.clone();
                        let provider = directory_provider.clone();
                        let completed = completed.clone();
                        let epoch = generation;
                        tokio::spawn(async move {
                            let result = crate::ui::text_directory::read(
                                &actor, &config.server_id, config.protocol, provider.as_deref(),
                            ).await;
                            let _ = completed.send((epoch, Outcome::Directory { result, reply })).await;
                        });
                    }
                    TransportCommand::Drop { reason } => {
                        generation += 1;
                        hello_ok = false;
                        let _ = events.send(TransportEvent::Disconnected { reason }).await;
                        if let Some(hello) = ready.clone() {
                            hello_ok = true;
                            if directory_supported {
                                let _ = events.send(TransportEvent::DirectorySupported).await;
                            }
                            let _ = events.send(TransportEvent::Ready { hello }).await;
                        } else if text_unsupported {
                            let _ = events.send(TransportEvent::TextUnsupported).await;
                        }
                    }
                    TransportCommand::Request(request) => {
                        if !hello_ok {
                            continue;
                        }
                        let events = events.clone();
                        let actor = actor.clone();
                        let completed = completed.clone();
                        let epoch = generation;
                        tokio::spawn(async move {
                            let outcome = perform(&actor, request, &events).await;
                            let _ = completed.send((epoch, outcome)).await;
                        });
                    }
                }
            }
            Some((epoch, outcome)) = completions.recv() => {
                if epoch != generation || !hello_ok {
                    if let Outcome::Directory { reply, .. } = outcome {
                        let _ = reply.send(Err("Подключение изменилось при обновлении списка разговоров".into()));
                    }
                    continue;
                }
                match outcome {
                    Outcome::Directory { result, reply } => {
                        match result {
                            Ok(directory) => {
                                if directory_provider.as_ref().is_some_and(|provider| provider != &directory.provider_instance_id)
                                    || directory_revision.is_some_and(|revision| directory.resource_revision < revision) {
                                    let _ = events.send(TransportEvent::DirectoryRejected {reason:"Не удалось подтвердить прежнее подключение".into()}).await;
                                    let _ = reply.send(Err("Подключение изменилось при обновлении списка разговоров".into()));
                                    continue;
                                }
                                ready = Some(directory.hello.clone());
                                directory_provider = Some(directory.provider_instance_id.clone());
                                directory_revision = Some(directory.resource_revision);
                                let _ = events.send(TransportEvent::DirectoryReady {
                                    hello: directory.hello,
                                    provider_instance_id: directory.provider_instance_id,
                                    reply: Some(reply),
                                }).await;
                            }
                            Err(reason) => {
                                let _ = events.send(TransportEvent::DirectoryRejected {reason:reason.clone()}).await;
                                let _ = reply.send(Err(reason));
                            }
                        }
                    }
                    Outcome::Frame(frame) | Outcome::Refused(frame) => {
                        let _ = events.send(TransportEvent::Frame(frame)).await;
                    }
                    Outcome::Lost(reason) => {
                        generation += 1;
                        ready = None;
                        hello_ok = false;
                        let _ = events.send(TransportEvent::Disconnected { reason }).await;
                    }
                }
            }
            event = connection.recv() => {
                match event {
                    Ok(ConnectionEvent::Ready { text_hello, directory_refresh_supported }) => {
                        generation += 1;
                        ready = None;
                        directory_provider = None;
                        directory_revision = None;
                        directory_supported = directory_refresh_supported;
                        text_unsupported = false;
                        if std::mem::replace(&mut hello_ok, false) {
                            let _ = events.send(TransportEvent::Disconnected { reason: "UI hello изменился".into() }).await;
                        }
                        let Some(text_hello) = text_hello else {
                            text_unsupported = true;
                            let _ = events.send(TransportEvent::TextUnsupported).await;
                            continue;
                        };
                        let frame = match serde_json::to_string(&text_hello) {
                            Ok(frame) => frame,
                            Err(e) => {
                                let _ = events.send(TransportEvent::HelloRejected { reason: format!("text_hello: {e}") }).await;
                                continue;
                            }
                        };
                        match wire::Hello::parse_with_protocol(&frame, &config.server_id, config.protocol) {
                            Ok(hello) => {
                                ready = Some(hello.clone());
                                hello_ok = true;
                                if directory_supported {
                                    let _ = events.send(TransportEvent::DirectorySupported).await;
                                }
                                let _ = events.send(TransportEvent::Ready { hello }).await;
                            }
                            Err(reason) => {
                                let _ = events.send(TransportEvent::HelloRejected { reason: format!("text_hello: {reason}") }).await;
                            }
                        }
                    }
                    Ok(ConnectionEvent::Disconnected) => {
                        generation += 1;
                        ready = None;
                        directory_provider = None;
                        directory_revision = None;
                        directory_supported = false;
                        let was_ready = std::mem::replace(&mut hello_ok, false);
                        let was_unsupported = std::mem::replace(&mut text_unsupported, false);
                        if was_ready || was_unsupported {
                            let _ = events.send(TransportEvent::Disconnected { reason: "UI соединение закрыто".into() }).await;
                        }
                    }
                    Ok(ConnectionEvent::ServerEvent { .. }) => {}
                    Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => {
                        generation += 1;
                        ready = None;
                        directory_provider = None;
                        directory_revision = None;
                        directory_supported = false;
                        let was_ready = std::mem::replace(&mut hello_ok, false);
                        let was_unsupported = std::mem::replace(&mut text_unsupported, false);
                        if was_ready || was_unsupported {
                            let _ = events.send(TransportEvent::Disconnected { reason: "UI connection events пропущены".into() }).await;
                        }
                    }
                    Err(tokio::sync::broadcast::error::RecvError::Closed) => break,
                }
            }
        }
    }
}

const TRANSPORT_LOSS_CODES: [&str; 3] = ["disconnected", "bad_frame", "hello_rejected"];

enum Outcome {
    Directory {
        result: Result<crate::ui::text_directory::Directory, String>,
        reply: super::transport::DirectoryReply,
    },
    Frame(String),

    Refused(String),

    Lost(String),
}

async fn perform(actor: &ActorHandle, request: TransportRequest, events: &mpsc::Sender<TransportEvent>) -> Outcome {
    let Ok(input) = serde_json::from_str::<Value>(&request.frame) else {
        return Outcome::Lost("frame не разобран".into());
    };
    let request_id = input
        .get("request_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let (sent, sent_rx) = oneshot::channel();
    let (respond, respond_rx) = oneshot::channel();
    if actor
        .commands
        .send(ActorCommand::Rpc {
            group: "text".into(),
            op: RPC_TEXT.into(),
            input,
            respond,
            write_signal: Some(WriteSignal::Confirmed(sent)),
        })
        .await
        .is_err()
    {
        return Outcome::Lost("UI actor остановлен".into());
    }

    if sent_rx.await.is_err() {
        return Outcome::Lost("кадр не записан: соединение разорвано".into());
    }
    let _ = events.send(TransportEvent::Written { ticket: request.ticket }).await;

    match respond_rx.await {
        Ok(Ok(result)) => match serde_json::to_string(&json!({
            "request_id": request_id, "ok": true, "result": result,
        })) {
            Ok(frame) => Outcome::Frame(frame),
            Err(e) => Outcome::Lost(format!("result: {e}")),
        },
        Ok(Err(error)) if TRANSPORT_LOSS_CODES.contains(&error.code.as_str()) => {
            Outcome::Lost(format!("{}: {}", error.code, error.message))
        }
        Ok(Err(error)) => match serde_json::to_string(&json!({
            "request_id": request_id,
            "ok": false,
            "error": {"code": error.code, "message": error.message},
        })) {
            Ok(frame) => Outcome::Refused(frame),
            Err(e) => Outcome::Lost(format!("error: {e}")),
        },
        Err(_) => Outcome::Lost("ответ потерян при разрыве соединения".into()),
    }
}

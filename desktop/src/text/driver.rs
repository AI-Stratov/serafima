use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::Arc;
use std::time::Duration;

use serde_json::Value;
use tokio::sync::{broadcast, mpsc, oneshot};

use super::config::TextConfig;
use super::store::{Command as StoreCommand, CommandState, Store};
use super::transport::{self, Ticket, TransportCommand, TransportEvent, TransportHandle, TransportRequest};
use super::wire::{self, EntryView, Mode, Mutation, Response, TurnState};

pub const MAX_IN_FLIGHT: usize = 8;
pub(crate) const TEXT_UNSUPPORTED_ERROR: &str = "native_text_unsupported";

pub const TERMINAL_POLL: Duration = Duration::from_secs(2);

pub const TRANSIENT_CODES: [&str; 4] = ["unavailable", "not_ready", "stopping", "timeout"];

pub type ReadReply = oneshot::Sender<Result<ReadResult, String>>;

#[derive(Debug, Clone)]
pub enum Read {
    Get {
        conversation_id: String,
        turn_id: String,
    },
    History {
        conversation_id: String,
        before_seq: Option<u64>,
        limit: u8,
    },
}

#[derive(Debug, Clone)]
pub struct ReadResult {
    pub entries: Vec<EntryView>,
    pub next_before_seq: Option<u64>,
    pub raw: Value,
}

#[derive(Debug)]
pub enum Command {
    Submit {
        conversation_id: String,
        text: String,
        mode: Mode,
        target_turn_id: Option<String>,
        reply: oneshot::Sender<Result<String, String>>,
    },
    SubmitBound {
        conversation_id: String,
        text: String,
        mode: Mode,
        target_turn_id: Option<String>,
        model_ref: Option<wire::ModelRef>,
        operation_key: Option<String>,
        reply: oneshot::Sender<Result<String, String>>,
    },
    Cancel {
        conversation_id: String,
        turn_id: String,
        reply: oneshot::Sender<Result<String, String>>,
    },
    Read {
        read: Read,
        reply: ReadReply,
    },

    Retry {
        local_id: String,
        reply: oneshot::Sender<Result<(), String>>,
    },
    Discard {
        local_id: String,
        reply: oneshot::Sender<Result<(), String>>,
    },

    Snapshot {
        events: Option<mpsc::Sender<SequencedEvent>>,
        reply: oneshot::Sender<TypedSnapshot>,
    },

    Peek {
        reply: oneshot::Sender<TypedSnapshot>,
    },
    RefreshDirectory {
        reply: super::transport::DirectoryReply,
    },
}

#[derive(Debug, Clone)]
pub enum Event {
    Connected,
    HelloRejected {
        reason: String,
    },
    Disconnected {
        reason: String,
    },
    Sent {
        local_id: String,
        request_id: String,
        op: &'static str,
    },
    Confirmed {
        local_id: String,
        receipt: Value,
    },
    Blocked {
        local_id: String,
        error: String,
    },
    TransientError {
        local_id: String,
        code: String,
        message: String,
    },
    TerminalRead {
        local_id: String,
        state: TurnState,
    },

    TerminalRemoveFailed {
        turn_id: String,
        reason: String,
    },
    Deleted {
        local_id: String,
    },
    Stopped,
}

#[derive(Clone, Default)]
pub struct SentHookInfo {
    pub local_id: String,
    pub op: &'static str,
}

#[derive(Clone, Default)]
pub struct CommitHookInfo {
    pub local_id: String,
    pub op: &'static str,
}

pub type WireHook = Arc<dyn Fn(&WireHookInfo) + Send + Sync>;
pub type SentHook = Arc<dyn Fn(&SentHookInfo) -> bool + Send + Sync>;
pub type CommitHook = Arc<dyn Fn(&CommitHookInfo) -> bool + Send + Sync>;

#[derive(Clone, Default)]
pub struct DriverHooks {
    pub on_wire: Option<WireHook>,
    pub on_sent: Option<SentHook>,
    pub on_commit: Option<CommitHook>,
}

#[derive(Debug, Clone)]
pub struct WireHookInfo {
    pub request_id: String,
    pub op: &'static str,
    pub ok: bool,
    pub input_id: Option<String>,
    pub turn_id: Option<String>,
}

pub struct DriverCore {
    config: TextConfig,
    store: Store,
    events: broadcast::Sender<Event>,
    hooks: DriverHooks,
    read_queue: HashMap<String, VecDeque<QueuedRead>>,

    attempted: HashSet<String>,

    reserved: HashSet<String>,

    outbound: Option<Ticket>,
    next_ticket: Ticket,
    connected: bool,
    peer_text_unsupported: bool,
    hello: Option<wire::Hello>,
    directory_refresh_supported: bool,
    directory: super::directory::DirectoryCache,

    emitted: u64,

    attached: Option<mpsc::Sender<SequencedEvent>>,

    transport: Option<TransportHandle>,

    cut_requested: bool,
}

#[derive(Debug, Clone)]
pub struct SequencedEvent {
    pub seq: u64,
    pub event: Event,
}

#[derive(Debug, Clone)]
pub struct TypedSnapshot {
    pub cursor: u64,
    pub connected: bool,
    pub hello: Option<wire::Hello>,
    pub remembered_directory: Option<wire::Hello>,
    pub directory_refresh_supported: bool,
    pub conversation_provider_instance_id: Option<String>,
    pub commands: Vec<StoreCommand>,
}

struct QueuedRead {
    read: Read,
    reply: ReadReply,
    terminal: bool,
}

enum FlightKind {
    Submit {
        local_id: String,
        input_id: String,
        conversation_id: String,
    },
    Cancel {
        local_id: String,
        conversation_id: String,
    },
    UserRead {
        conversation_id: String,
        read: Read,
        reply: ReadReply,
    },
    TerminalRead {
        conversation_id: String,
    },
}

struct Flight {
    op: &'static str,
    turn_id: Option<String>,
    ticket: Ticket,
    written: bool,
    kind: FlightKind,
}

impl DriverCore {
    pub fn new(
        config: TextConfig,
        store: Store,
        hooks: DriverHooks,
    ) -> (
        DriverCore,
        mpsc::Sender<Command>,
        mpsc::Receiver<Command>,
        broadcast::Receiver<Event>,
    ) {
        let transport = transport::spawn(config.clone());
        Self::with_transport(config, store, hooks, transport)
    }

    pub fn with_transport(
        config: TextConfig,
        store: Store,
        hooks: DriverHooks,
        transport: TransportHandle,
    ) -> (
        DriverCore,
        mpsc::Sender<Command>,
        mpsc::Receiver<Command>,
        broadcast::Receiver<Event>,
    ) {
        let (events, subscriber) = broadcast::channel(256);
        let (command_tx, command_rx) = mpsc::channel(64);
        let directory = super::directory::DirectoryCache::open(store.data_dir(), &config);
        (
            DriverCore {
                transport: Some(transport),
                config,
                store,
                events,
                hooks,
                read_queue: HashMap::new(),
                attempted: HashSet::new(),
                reserved: HashSet::new(),
                outbound: None,
                next_ticket: 0,
                connected: false,
                peer_text_unsupported: false,
                hello: None,
                directory_refresh_supported: false,
                directory,
                emitted: 0,
                attached: None,
                cut_requested: false,
            },
            command_tx,
            command_rx,
            subscriber,
        )
    }

    fn emit(&mut self, event: Event) {
        self.emitted += 1;
        let _ = self.events.send(event.clone());
        if let Some(attached) = &self.attached {
            let _ = attached.try_send(SequencedEvent {
                seq: self.emitted,
                event,
            });
        }
    }

    fn snapshot(&self) -> TypedSnapshot {
        TypedSnapshot {
            cursor: self.emitted,
            connected: self.connected,
            hello: self.hello.clone(),
            remembered_directory: self.directory.value(),
            directory_refresh_supported: self.directory_refresh_supported,
            conversation_provider_instance_id: self.store.provider().map(str::to_string),
            commands: self.store.commands().to_vec(),
        }
    }

    fn append_mutation(&mut self, mutation: Mutation, reply: oneshot::Sender<Result<String, String>>) {
        match self.store.append(&self.config.server_id, mutation) {
            Ok(command) => {
                let _ = reply.send(Ok(command.local_id));
            }
            Err(e) => {
                let _ = reply.send(Err(e));
            }
        }
    }

    fn handle_command(&mut self, command: Command, transport: &TransportHandle) {
        let command = if self.peer_text_unsupported {
            match command {
                Command::Submit { reply, .. } | Command::SubmitBound { reply, .. } | Command::Cancel { reply, .. } => {
                    let _ = reply.send(Err(TEXT_UNSUPPORTED_ERROR.into()));
                    return;
                }
                Command::Read { reply, .. } => {
                    let _ = reply.send(Err(TEXT_UNSUPPORTED_ERROR.into()));
                    return;
                }
                Command::Retry { reply, .. } | Command::RefreshDirectory { reply } => {
                    let _ = reply.send(Err(TEXT_UNSUPPORTED_ERROR.into()));
                    return;
                }
                command => command,
            }
        } else {
            command
        };
        match command {
            Command::RefreshDirectory { reply } => {
                if !self.directory_refresh_supported
                    || !self
                        .store
                        .matches_endpoint(&self.config.server_id, &self.config.fingerprint)
                {
                    let _ = reply.send(Err(
                        "Обновите клиент или подключитесь к серверу с поддержкой рабочих областей".into(),
                    ));
                } else if let Err(error) = transport
                    .requests
                    .try_send(TransportCommand::RefreshDirectory { reply })
                    && let TransportCommand::RefreshDirectory { reply } = error.into_inner()
                {
                    let _ = reply.send(Err("Не удалось обновить список разговоров".into()));
                }
            }
            Command::Submit {
                conversation_id,
                text,
                mode,
                target_turn_id,
                reply,
            } => {
                let input_id = format!("in-{}", self.store.last_local_seq() + 1);
                let mutation = Mutation::Submit {
                    conversation_id,
                    input_id,
                    text,
                    mode,
                    target_turn_id,
                    model_ref: None,
                };
                self.append_mutation(mutation, reply);
            }
            Command::SubmitBound {
                conversation_id,
                text,
                mode,
                target_turn_id,
                model_ref,
                operation_key,
                reply,
            } => {
                let outcome = (|| {
                    if model_ref.is_some() && self.config.protocol != wire::TextProtocol::V3 {
                        return Err("Подключение не поддерживает выбор модели".into());
                    }
                    let keyed = operation_key.is_some();
                    if model_ref.is_some() && !keyed {
                        return Err("bad_operation_key".into());
                    }
                    let input_id = match operation_key {
                        Some(key) => self.store.keyed_input_id(
                            &self.config.server_id,
                            &self.config.fingerprint,
                            &conversation_id,
                            &key,
                        )?,
                        None => format!("in-{}", self.store.last_local_seq() + 1),
                    };
                    let mutation = Mutation::Submit {
                        conversation_id,
                        input_id,
                        text,
                        mode,
                        target_turn_id,
                        model_ref,
                    };
                    (if keyed {
                        self.store.append_reused(&self.config.server_id, mutation)
                    } else {
                        self.store.append(&self.config.server_id, mutation)
                    })
                    .map(|command| command.local_id)
                })();
                let _ = reply.send(outcome);
            }
            Command::Cancel {
                conversation_id,
                turn_id,
                reply,
            } => {
                self.append_mutation(
                    Mutation::Cancel {
                        conversation_id,
                        turn_id,
                    },
                    reply,
                );
            }
            Command::Read { read, reply } => {
                let (mutation, conversation_id) = match &read {
                    Read::Get {
                        conversation_id,
                        turn_id,
                    } => (
                        Mutation::Get {
                            conversation_id: conversation_id.clone(),
                            turn_id: turn_id.clone(),
                        },
                        conversation_id.clone(),
                    ),
                    Read::History {
                        conversation_id,
                        before_seq,
                        limit,
                    } => (
                        Mutation::History {
                            conversation_id: conversation_id.clone(),
                            before_seq: *before_seq,
                            limit: *limit,
                        },
                        conversation_id.clone(),
                    ),
                };
                if let Err(e) = mutation.validate() {
                    let _ = reply.send(Err(e));
                    return;
                }
                self.read_queue
                    .entry(conversation_id)
                    .or_default()
                    .push_back(QueuedRead {
                        read,
                        reply,
                        terminal: false,
                    });
            }
            Command::Snapshot { events, reply } => {
                self.attached = events;
                let _ = reply.send(self.snapshot());
            }
            Command::Peek { reply } => {
                let _ = reply.send(self.snapshot());
            }
            Command::Retry { local_id, reply } => {
                let outcome = self.store.retry(&local_id).map(|()| {
                    self.attempted.remove(&local_id);
                    self.reserved.remove(&local_id);
                });
                let _ = reply.send(outcome);
            }
            Command::Discard { local_id, reply } => {
                let outcome = self.store.discard(&local_id).map(|()| {
                    self.attempted.remove(&local_id);
                    self.reserved.remove(&local_id);
                });
                let _ = reply.send(outcome);
            }
        }
    }

    fn send_due(
        &mut self,
        transport: &mut TransportHandle,
        flights: &mut HashMap<String, Flight>,
        cancel_active: &mut HashSet<String>,
        read_active: &mut HashSet<String>,
        request_counter: &mut u64,
    ) {
        if !self.connected || self.outbound.is_some() || flights.len() >= MAX_IN_FLIGHT {
            return;
        }
        let mut candidate: Option<(&'static str, Mutation, Flight)> = None;
        for command in self.store.commands() {
            if command.state != CommandState::Pending || self.attempted.contains(&command.local_id) {
                continue;
            }
            match &command.mutation {
                Mutation::Cancel {
                    conversation_id,
                    turn_id,
                } => {
                    if cancel_active.contains(conversation_id) || self.reserved.contains(&command.local_id) {
                        continue;
                    }
                    candidate = Some((
                        "cancel",
                        command.mutation.clone(),
                        Flight {
                            op: "cancel",
                            turn_id: Some(turn_id.clone()),
                            ticket: 0,
                            written: false,
                            kind: FlightKind::Cancel {
                                local_id: command.local_id.clone(),
                                conversation_id: conversation_id.clone(),
                            },
                        },
                    ));
                    break;
                }
                Mutation::Submit {
                    conversation_id,
                    input_id,
                    ..
                } => {
                    if submit_gate(self.store.commands(), conversation_id, command.local_seq)
                        || self.reserved.contains(&command.local_id)
                    {
                        continue;
                    }
                    candidate = Some((
                        "submit",
                        command.mutation.clone(),
                        Flight {
                            op: "submit",
                            turn_id: None,
                            ticket: 0,
                            written: false,
                            kind: FlightKind::Submit {
                                local_id: command.local_id.clone(),
                                input_id: input_id.clone(),
                                conversation_id: conversation_id.clone(),
                            },
                        },
                    ));
                    break;
                }
                _ => {}
            }
        }
        if candidate.is_none() {
            let mut next_read = None;
            for (conversation_id, queue) in self.read_queue.iter_mut() {
                if read_active.contains(conversation_id) {
                    continue;
                }
                if let Some(queued) = queue.pop_front() {
                    next_read = Some((conversation_id.clone(), queued));
                    break;
                }
            }
            if let Some((conversation_id, queued)) = next_read {
                let (op, mutation, turn_id) = match &queued.read {
                    Read::Get { turn_id, .. } => (
                        "get",
                        Mutation::Get {
                            conversation_id: conversation_id.clone(),
                            turn_id: turn_id.clone(),
                        },
                        Some(turn_id.clone()),
                    ),
                    Read::History { before_seq, limit, .. } => (
                        "history",
                        Mutation::History {
                            conversation_id: conversation_id.clone(),
                            before_seq: *before_seq,
                            limit: *limit,
                        },
                        None,
                    ),
                };
                let QueuedRead { read, reply, terminal } = queued;
                let kind = if terminal {
                    FlightKind::TerminalRead { conversation_id }
                } else {
                    FlightKind::UserRead {
                        conversation_id,
                        read,
                        reply,
                    }
                };
                candidate = Some((
                    op,
                    mutation,
                    Flight {
                        op,
                        turn_id,
                        ticket: 0,
                        written: false,
                        kind,
                    },
                ));
            }
        }
        let Some((op, mutation, mut flight)) = candidate else {
            return;
        };
        let local_id = match &flight.kind {
            FlightKind::Submit { local_id, .. } | FlightKind::Cancel { local_id, .. } => Some(local_id.clone()),
            _ => None,
        };
        *request_counter += 1;
        let request_id = format!("req-{request_counter}");

        if let (Some(local_id), Some(hook)) = (local_id.as_deref(), self.hooks.on_commit.as_ref())
            && hook(&CommitHookInfo {
                local_id: local_id.to_string(),
                op,
            })
        {
            self.cut_requested = true;
            return;
        }
        let frame = match mutation.to_wire_request(&request_id) {
            Ok(frame) => frame,
            Err(e) => {
                let reason = format!("{op} frame: {e}");
                let _ = transport
                    .requests
                    .try_send(TransportCommand::Drop { reason: reason.clone() });
                self.disconnect(flights, cancel_active, read_active, &mut HashSet::new(), &reason);
                return;
            }
        };
        let ticket = self.next_ticket;
        self.next_ticket += 1;
        match transport
            .requests
            .try_send(TransportCommand::Request(TransportRequest { ticket, frame }))
        {
            Ok(()) => {
                flight.ticket = ticket;
                self.outbound = Some(ticket);
                if let Some(local_id) = &local_id {
                    self.reserved.insert(local_id.clone());
                }
                flights.insert(request_id, flight);
            }
            Err(mpsc::error::TrySendError::Full(_)) => {}
            Err(mpsc::error::TrySendError::Closed(_)) => {
                self.clear_live();
                self.emit(Event::Disconnected {
                    reason: "transport остановлен".into(),
                });
            }
        }
    }

    fn handle_transport(
        &mut self,
        event: TransportEvent,
        transport: &TransportHandle,
        flights: &mut HashMap<String, Flight>,
        cancel_active: &mut HashSet<String>,
        read_active: &mut HashSet<String>,
        terminal_waiting: &mut HashSet<String>,
    ) {
        match event {
            TransportEvent::DirectorySupported => {
                self.directory_refresh_supported = true;
                self.store.require_provider();
            }
            TransportEvent::DirectoryReady {
                hello,
                provider_instance_id,
                reply,
            } => {
                let validated = if self.directory_refresh_supported {
                    hello.validate_directory(&self.config.server_id).and_then(|()| {
                        self.store.bind_provider(
                            &self.config.server_id,
                            &self.config.fingerprint,
                            &provider_instance_id,
                        )
                    })
                } else {
                    Err("identity_not_negotiated".to_string())
                };
                if validated.is_ok() {
                    if !self.connected {
                        self.outbound = None;
                        self.attempted.clear();
                    }
                    self.directory.remember(&hello);
                    self.hello = Some(hello);
                    self.connected = true;
                    self.emit(Event::Connected);
                } else {
                    let reason = "Не удалось подтвердить прежнее подключение. Набранный текст сохранён.".to_string();
                    self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                    self.emit(Event::HelloRejected { reason });
                }
                if let Some(reply) = reply {
                    let _ = reply.send(validated.map_err(|_| "Не удалось подтвердить прежнее подключение".into()));
                }
            }
            TransportEvent::DirectoryRejected { reason } => {
                let supported = self.directory_refresh_supported;
                self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                self.directory_refresh_supported = supported;
                self.emit(Event::HelloRejected { reason });
            }
            TransportEvent::Ready { hello } => {
                self.peer_text_unsupported = false;
                if !self
                    .store
                    .matches_endpoint(&self.config.server_id, &self.config.fingerprint)
                    || (self.store.requires_provider() && !self.directory_refresh_supported)
                {
                    let reason = "Сервер не подтвердил прежнее подключение. Набранный текст сохранён.".to_string();
                    self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                    self.emit(Event::HelloRejected { reason });
                    return;
                }
                if self.directory_refresh_supported {
                    self.connected = false;
                    self.hello = None;
                    let (reply, _response) = oneshot::channel();
                    if transport
                        .requests
                        .try_send(TransportCommand::RefreshDirectory { reply })
                        .is_err()
                    {
                        let reason = "Не удалось подтвердить прежнее подключение".to_string();
                        self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                        self.emit(Event::HelloRejected { reason });
                    }
                    return;
                }
                self.directory.remember(&hello);
                self.connected = true;
                self.hello = Some(hello);
                self.outbound = None;
                self.attempted.clear();
                self.emit(Event::Connected);
            }

            TransportEvent::Scheduled { .. } => {}
            TransportEvent::Written { ticket } => {
                self.outbound = None;
                let sent = flights.iter_mut().find_map(|(request_id, flight)| {
                    (flight.ticket == ticket && !flight.written).then(|| {
                        flight.written = true;
                        let conversation_id = match &flight.kind {
                            FlightKind::Submit { conversation_id, .. }
                            | FlightKind::Cancel { conversation_id, .. }
                            | FlightKind::UserRead { conversation_id, .. }
                            | FlightKind::TerminalRead { conversation_id } => conversation_id.clone(),
                        };
                        let local_id = match &flight.kind {
                            FlightKind::Submit { local_id, .. } | FlightKind::Cancel { local_id, .. } => {
                                Some(local_id.clone())
                            }
                            _ => None,
                        };
                        let is_cancel = matches!(flight.kind, FlightKind::Cancel { .. });
                        (request_id.clone(), flight.op, conversation_id, local_id, is_cancel)
                    })
                });
                if let Some((request_id, op, conversation_id, local_id, is_cancel)) = sent {
                    match &local_id {
                        Some(local_id) => {
                            self.reserved.remove(local_id);
                            self.attempted.insert(local_id.clone());
                            if is_cancel {
                                cancel_active.insert(conversation_id);
                            }
                        }
                        None => {
                            read_active.insert(conversation_id);
                        }
                    }
                    self.emit(Event::Sent {
                        local_id: local_id.clone().unwrap_or_default(),
                        request_id,
                        op,
                    });
                    if let Some(hook) = self.hooks.on_sent.as_ref()
                        && hook(&SentHookInfo {
                            local_id: local_id.unwrap_or_default(),
                            op,
                        })
                    {
                        self.cut_requested = true;
                    }
                }
            }
            TransportEvent::Frame(text) => match Response::parse(&text) {
                Ok(response) => self.handle_response(response, flights, cancel_active, read_active, terminal_waiting),
                Err(e) => {
                    let reason = format!("невозможный кадр: {e}");
                    let _ = transport
                        .requests
                        .try_send(TransportCommand::Drop { reason: reason.clone() });
                    self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                }
            },
            TransportEvent::Disconnected { reason } => {
                self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
            }
            TransportEvent::HelloRejected { reason } => {
                self.disconnect(flights, cancel_active, read_active, terminal_waiting, &reason);
                self.emit(Event::HelloRejected { reason });
            }
            TransportEvent::TextUnsupported => {
                self.disconnect(
                    flights,
                    cancel_active,
                    read_active,
                    terminal_waiting,
                    TEXT_UNSUPPORTED_ERROR,
                );
                self.peer_text_unsupported = true;
                for (_, queue) in self.read_queue.drain() {
                    for queued in queue {
                        let _ = queued.reply.send(Err(TEXT_UNSUPPORTED_ERROR.into()));
                    }
                }
                self.emit(Event::HelloRejected {
                    reason: "Сервер не поддерживает текстовый протокол в этом подключении".into(),
                });
            }
        }
    }

    fn disconnect(
        &mut self,
        flights: &mut HashMap<String, Flight>,
        cancel_active: &mut HashSet<String>,
        read_active: &mut HashSet<String>,
        terminal_waiting: &mut HashSet<String>,
        reason: &str,
    ) {
        self.clear_live();
        for (_, flight) in flights.drain() {
            if let FlightKind::UserRead {
                conversation_id,
                read,
                reply,
            } = flight.kind
            {
                if flight.written {
                    let _ = reply.send(Err(if reason == TEXT_UNSUPPORTED_ERROR {
                        reason.to_string()
                    } else {
                        format!("disconnect: {reason}")
                    }));
                } else {
                    self.read_queue
                        .entry(conversation_id)
                        .or_default()
                        .push_front(QueuedRead {
                            read,
                            reply,
                            terminal: false,
                        });
                }
            }
        }
        cancel_active.clear();
        read_active.clear();

        terminal_waiting.clear();
        self.emit(Event::Disconnected {
            reason: reason.to_string(),
        });
    }

    fn clear_live(&mut self) {
        self.peer_text_unsupported = false;
        self.directory_refresh_supported = false;
        self.connected = false;
        self.hello = None;
        self.outbound = None;
        self.reserved.clear();
    }

    fn handle_response(
        &mut self,
        response: Response,
        flights: &mut HashMap<String, Flight>,
        cancel_active: &mut HashSet<String>,
        read_active: &mut HashSet<String>,
        terminal_waiting: &mut HashSet<String>,
    ) {
        let (request_id, ok, result, code, message) = match response {
            Response::Ok { request_id, result } => (request_id, true, Some(result), None, None),
            Response::Err {
                request_id,
                code,
                message,
            } => (request_id, false, None, Some(code), Some(message)),
        };
        let Some(flight) = flights.remove(&request_id) else {
            return;
        };
        let Flight { op, turn_id, kind, .. } = flight;
        if let Some(hook) = self.hooks.on_wire.as_ref() {
            let (input_id, hook_turn_id) = match &kind {
                FlightKind::Submit { input_id, .. } => (Some(input_id.clone()), None),
                _ => (None, turn_id.clone()),
            };
            hook(&WireHookInfo {
                request_id,
                op,
                ok,
                input_id,
                turn_id: hook_turn_id,
            });
        }
        match kind {
            FlightKind::Submit { local_id, .. } => {
                self.settle_command(&local_id, ok, result, code, message);
            }
            FlightKind::Cancel {
                local_id,
                conversation_id,
            } => {
                cancel_active.remove(&conversation_id);
                self.settle_command(&local_id, ok, result, code, message);
            }
            FlightKind::UserRead {
                conversation_id, reply, ..
            } => {
                read_active.remove(&conversation_id);
                let outcome = match (ok, result) {
                    (true, Some(result)) => match parse_read_result(op, &result, self.config.protocol) {
                        Ok((entries, next_before_seq)) => Ok(ReadResult {
                            entries,
                            next_before_seq,
                            raw: result,
                        }),
                        Err(e) => Err(e),
                    },
                    (false, _) => Err(format!("{}: {}", code.unwrap_or_default(), message.unwrap_or_default())),
                    (true, None) => Err("ok response без result".into()),
                };
                let _ = reply.send(outcome);
            }
            FlightKind::TerminalRead { conversation_id } => {
                read_active.remove(&conversation_id);
                if let Some(turn_id) = turn_id {
                    terminal_waiting.remove(&turn_id);
                }
                if ok
                    && let Some(result) = result
                    && let Ok(entry) = wire::parse_get_result_with_protocol(&result, self.config.protocol)
                {
                    self.apply_terminal_entry(&entry);
                }
            }
        }
    }

    fn command_snapshot(&self, local_id: &str) -> Option<(CommandState, Option<Value>)> {
        self.store
            .commands()
            .iter()
            .find(|command| command.local_id == local_id)
            .map(|command| (command.state, command.receipt.clone()))
    }

    fn settle_command(
        &mut self,
        local_id: &str,
        ok: bool,
        result: Option<Value>,
        code: Option<String>,
        message: Option<String>,
    ) {
        if ok {
            let receipt = result.expect("ok response несёт result");
            match self.store.confirm(local_id, receipt.clone()) {
                Ok(()) => self.emit(Event::Confirmed {
                    local_id: local_id.to_string(),
                    receipt,
                }),
                Err(e) => match self.command_snapshot(local_id) {
                    Some((CommandState::Confirmed, Some(prev))) if prev == receipt => {}
                    _ => self.block_local(local_id, format!("receipt: {e}")),
                },
            }
            return;
        }

        if let Some((CommandState::Confirmed, _)) = self.command_snapshot(local_id) {
            return;
        }
        let code = code.unwrap_or_default();
        let message = message.unwrap_or_default();
        if TRANSIENT_CODES.contains(&code.as_str()) {
            self.emit(Event::TransientError {
                local_id: local_id.to_string(),
                code,
                message,
            });
            return;
        }
        self.block_local(local_id, format!("{code}: {message}"));
    }

    fn block_local(&mut self, local_id: &str, error: String) {
        let error = match self.store.block(local_id, &error) {
            Ok(()) => error,
            Err(e) => format!("block: {e}"),
        };
        self.emit(Event::Blocked {
            local_id: local_id.to_string(),
            error,
        });
    }

    fn enqueue_terminal_reads(&mut self, read_active: &HashSet<String>, terminal_waiting: &mut HashSet<String>) {
        for command in self.store.commands() {
            if command.state != CommandState::Confirmed {
                continue;
            }
            let (conversation_id, turn_id) = match (&command.mutation, command.receipt.as_ref()) {
                (Mutation::Submit { conversation_id, .. }, Some(receipt)) => {
                    match receipt.get("turn_id").and_then(Value::as_str) {
                        Some(turn_id) => (conversation_id.clone(), turn_id.to_string()),
                        None => continue,
                    }
                }
                (
                    Mutation::Cancel {
                        conversation_id,
                        turn_id,
                    },
                    _,
                ) => (conversation_id.clone(), turn_id.clone()),
                _ => continue,
            };
            if terminal_waiting.contains(&turn_id) || read_active.contains(&conversation_id) {
                continue;
            }
            terminal_waiting.insert(turn_id.clone());
            self.read_queue
                .entry(conversation_id.clone())
                .or_default()
                .push_back(QueuedRead {
                    read: Read::Get {
                        conversation_id,
                        turn_id,
                    },
                    reply: oneshot::channel().0,
                    terminal: true,
                });
        }
    }

    fn apply_terminal_entry(&mut self, entry: &EntryView) {
        if !entry.state.is_terminal() {
            return;
        }
        let local_id = self.store.commands().iter().rev().find_map(|command| {
            if command.state != CommandState::Confirmed {
                return None;
            }
            let matches = match (&command.mutation, command.receipt.as_ref()) {
                (Mutation::Submit { conversation_id, .. }, Some(receipt)) => {
                    conversation_id == &entry.conversation_id
                        && receipt.get("turn_id").and_then(Value::as_str) == Some(entry.turn_id.as_str())
                }
                (
                    Mutation::Cancel {
                        conversation_id,
                        turn_id,
                    },
                    _,
                ) => conversation_id == &entry.conversation_id && turn_id == &entry.turn_id,
                _ => false,
            };
            matches.then(|| command.local_id.clone())
        });
        let Some(local_id) = local_id else {
            self.emit(Event::TerminalRemoveFailed {
                turn_id: entry.turn_id.clone(),
                reason: "confirmed строка с этим turn не найдена".into(),
            });
            return;
        };
        if let Err(e) = self.store.remove_terminal(&local_id, entry) {
            self.emit(Event::TerminalRemoveFailed {
                turn_id: entry.turn_id.clone(),
                reason: e,
            });
            return;
        }
        self.emit(Event::TerminalRead {
            local_id: local_id.clone(),
            state: entry.state,
        });
        self.emit(Event::Deleted { local_id });
    }
}

fn submit_gate(commands: &[super::store::Command], conversation_id: &str, seq: u64) -> bool {
    commands.iter().any(|command| {
        command.local_seq < seq
            && matches!(command.state, CommandState::Pending | CommandState::Blocked)
            && matches!(&command.mutation, Mutation::Submit { conversation_id: c, .. } if c == conversation_id)
    })
}

fn parse_read_result(
    op: &str,
    result: &Value,
    protocol: wire::TextProtocol,
) -> Result<(Vec<EntryView>, Option<u64>), String> {
    match op {
        "get" => Ok((vec![wire::parse_get_result_with_protocol(result, protocol)?], None)),
        _ => wire::parse_history_result_with_protocol(result, protocol),
    }
}

pub async fn run(mut driver: DriverCore, mut commands: mpsc::Receiver<Command>, mut shutdown: oneshot::Receiver<()>) {
    let mut transport = driver.transport.take().expect("transport поднят в DriverCore::new");
    let mut stop = transport.take_stop();
    let mut flights: HashMap<String, Flight> = HashMap::new();
    let mut cancel_active: HashSet<String> = HashSet::new();
    let mut read_active: HashSet<String> = HashSet::new();
    let mut terminal_waiting: HashSet<String> = HashSet::new();
    let mut request_counter: u64 = 0;
    let mut terminal_tick = tokio::time::interval(TERMINAL_POLL);
    terminal_tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);

    loop {
        tokio::select! {
            _ = &mut shutdown => break,
            command = commands.recv() => {
                match command {
                    None => break,
                    Some(command) => driver.handle_command(command, &transport),
                }
            }
            _ = terminal_tick.tick() => {
                driver.enqueue_terminal_reads(&read_active, &mut terminal_waiting);
            }
            event = transport.events.recv() => {
                match event {
                    None => break,
                    Some(event) => {
                        driver.handle_transport(event, &transport, &mut flights, &mut cancel_active, &mut read_active, &mut terminal_waiting);
                    }
                }
            }
        }
        driver.send_due(
            &mut transport,
            &mut flights,
            &mut cancel_active,
            &mut read_active,
            &mut request_counter,
        );
        if driver.cut_requested {
            break;
        }
    }
    for (_, flight) in flights.drain() {
        if let FlightKind::UserRead { reply, .. } = flight.kind {
            let _ = reply.send(Err("driver остановлен".into()));
        }
    }
    for (_, queue) in driver.read_queue.drain() {
        for queued in queue {
            let _ = queued.reply.send(Err("driver остановлен".into()));
        }
    }
    if let Some(stop) = stop.take() {
        let _ = stop.send(());
    }
    driver.clear_live();
    driver.emit(Event::Stopped);
}

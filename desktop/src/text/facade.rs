use std::collections::VecDeque;

use tokio::sync::{mpsc, oneshot};

use super::driver::{Command, Read, ReadResult, SequencedEvent, TypedSnapshot};
use super::wire::Mode;

#[derive(Clone)]
pub struct Facade {
    commands: mpsc::Sender<Command>,
}

impl Facade {
    pub fn new(commands: mpsc::Sender<Command>) -> Facade {
        Facade { commands }
    }

    pub async fn snapshot(&self, events: Option<mpsc::Sender<SequencedEvent>>) -> Result<TypedSnapshot, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Snapshot { events, reply })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())
    }

    pub async fn peek(&self) -> Result<TypedSnapshot, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Peek { reply })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())
    }

    pub async fn refresh_directory(&self) -> Result<(), String> {
        let (reply, response) = oneshot::channel();
        self.commands
            .send(Command::RefreshDirectory { reply })
            .await
            .map_err(|_| "Подключение закрыто".to_string())?;
        response
            .await
            .map_err(|_| "Ответ каталога разговоров потерян".to_string())?
    }

    pub async fn submit(
        &self,
        conversation_id: String,
        text: String,
        mode: Mode,
        target_turn_id: Option<String>,
    ) -> Result<String, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Submit {
                conversation_id,
                text,
                mode,
                target_turn_id,
                reply,
            })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }

    pub async fn cancel(&self, conversation_id: String, turn_id: String) -> Result<String, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Cancel {
                conversation_id,
                turn_id,
                reply,
            })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }

    pub async fn submit_bound(
        &self,
        conversation_id: String,
        text: String,
        mode: Mode,
        target_turn_id: Option<String>,
        model_ref: Option<super::wire::ModelRef>,
        operation_key: Option<String>,
    ) -> Result<String, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::SubmitBound {
                conversation_id,
                text,
                mode,
                target_turn_id,
                model_ref,
                operation_key,
                reply,
            })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }

    pub async fn read(&self, read: Read) -> Result<ReadResult, String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Read { read, reply })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }

    pub async fn retry(&self, local_id: String) -> Result<(), String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Retry { local_id, reply })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }

    pub async fn discard(&self, local_id: String) -> Result<(), String> {
        let (reply, reply_rx) = oneshot::channel();
        self.commands
            .send(Command::Discard { local_id, reply })
            .await
            .map_err(|_| "driver остановлен".to_string())?;
        reply_rx.await.map_err(|_| "driver остановлен".to_string())?
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SequenceGap {
    pub expected: u64,
    pub actual: u64,
}

impl std::fmt::Display for SequenceGap {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "expected sequence {}, got {}", self.expected, self.actual)
    }
}

impl std::error::Error for SequenceGap {}

pub fn drain_buffer(buffer: &mut VecDeque<SequencedEvent>, cursor: &mut u64) -> Result<(), SequenceGap> {
    while let Some(front) = buffer.front() {
        if front.seq <= *cursor {
            buffer.pop_front();
            continue;
        }
        if front.seq > *cursor + 1 {
            return Err(SequenceGap {
                expected: *cursor + 1,
                actual: front.seq,
            });
        }
        *cursor = front.seq;
        buffer.pop_front();
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::super::driver::Event;
    use super::*;

    fn event(seq: u64) -> SequencedEvent {
        SequencedEvent {
            seq,
            event: Event::Connected,
        }
    }

    #[test]
    fn buffer_discards_seq_at_or_below_cursor_and_flags_gap() {
        let mut cursor = 3u64;
        let mut buffer: VecDeque<SequencedEvent> = [2u64, 4, 6].into_iter().map(event).collect();
        assert_eq!(
            drain_buffer(&mut buffer, &mut cursor),
            Err(SequenceGap { expected: 5, actual: 6 })
        );
        assert_eq!(cursor, 4);
        assert_eq!(buffer.len(), 1);
        buffer.pop_front();
        buffer.extend([5u64, 6].into_iter().map(event));
        assert!(drain_buffer(&mut buffer, &mut cursor).is_ok());
        assert_eq!(cursor, 6);
        assert!(buffer.is_empty());
    }

    async fn wait_event(subscriber: &mut tokio::sync::broadcast::Receiver<Event>) -> Event {
        loop {
            match tokio::time::timeout(std::time::Duration::from_secs(2), subscriber.recv()).await {
                Ok(Ok(event)) => return event,
                Ok(Err(tokio::sync::broadcast::error::RecvError::Lagged(_))) => continue,
                other => panic!("событие драйвера не пришло: {other:?}"),
            }
        }
    }

    #[tokio::test]
    async fn subscribe_starts_at_snapshot_cursor_and_gap_requires_refresh() {
        use super::super::config::TextConfig;
        use super::super::driver::DriverCore;
        use super::super::store::Store;
        use super::super::transport::{TransportEvent, TransportHandle};
        use super::super::wire::{Conversation, Hello};

        let dir = std::env::temp_dir().join(format!("facade-test-{}", std::process::id()));
        let store = Store::open(&dir).expect("store");
        let config = TextConfig {
            protocol: super::super::wire::TextProtocol::V1,
            server_id: "srv".into(),
            url: "wss://host/ws".into(),
            fingerprint: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".into(),
            token_file: "/tmp/t".into(),
            data_dir: dir.clone(),
        };
        let (req_tx, _req_rx) = mpsc::channel(8);
        let (ev_tx, ev_rx) = mpsc::channel(8);
        let (core, commands, command_rx, mut driver_events) = DriverCore::with_transport(
            config,
            store,
            super::super::driver::DriverHooks::default(),
            TransportHandle::new(req_tx, ev_rx, None),
        );
        let facade = Facade::new(commands);
        let (shutdown_tx, shutdown_rx) = oneshot::channel();
        let run_handle = tokio::spawn(super::super::driver::run(core, command_rx, shutdown_rx));

        let hello = Hello {
            server_id: "srv".into(),
            conversations: vec![Conversation {
                conversation_id: "a".into(),
                title: "a".into(),
            }],
            default_conversation_id: "a".into(),
        };
        ev_tx
            .send(TransportEvent::Ready { hello: hello.clone() })
            .await
            .unwrap();
        assert!(matches!(wait_event(&mut driver_events).await, Event::Connected));
        ev_tx
            .send(TransportEvent::Disconnected { reason: "drop".into() })
            .await
            .unwrap();
        assert!(matches!(
            wait_event(&mut driver_events).await,
            Event::Disconnected { .. }
        ));

        let (tx, mut rx) = mpsc::channel(1);
        let snapshot = facade.snapshot(Some(tx)).await.expect("snapshot");
        assert_eq!(snapshot.cursor, 2);
        assert!(!snapshot.connected, "после Disconnected ядро не подключено");
        assert!(snapshot.hello.is_none(), "после Disconnected live hello отсутствует");
        assert!(rx.try_recv().is_err(), "события до подписки не приходят задним числом");

        ev_tx
            .send(TransportEvent::Ready { hello: hello.clone() })
            .await
            .unwrap();
        assert!(matches!(wait_event(&mut driver_events).await, Event::Connected));
        let first = rx.recv().await.expect("первое событие после подписки");
        assert_eq!(first.seq, 3);

        ev_tx
            .send(TransportEvent::Disconnected { reason: "drop".into() })
            .await
            .unwrap();
        assert!(matches!(
            wait_event(&mut driver_events).await,
            Event::Disconnected { .. }
        ));
        for _ in 0..3 {
            ev_tx
                .send(TransportEvent::Ready { hello: hello.clone() })
                .await
                .unwrap();
            assert!(matches!(wait_event(&mut driver_events).await, Event::Connected));
            ev_tx
                .send(TransportEvent::Disconnected { reason: "drop".into() })
                .await
                .unwrap();
            assert!(matches!(
                wait_event(&mut driver_events).await,
                Event::Disconnected { .. }
            ));
        }
        let late = rx.recv().await.expect("событие после переполнения");
        let late_seq = late.seq;
        assert_eq!(late_seq, first.seq + 1, "без чтения буфера доставка стоит");
        let mut buffer: VecDeque<SequencedEvent> = VecDeque::from(vec![first, late]);
        let mut cursor = snapshot.cursor;
        assert!(
            drain_buffer(&mut buffer, &mut cursor).is_ok(),
            "доставленные события без дыр"
        );

        ev_tx
            .send(TransportEvent::Ready { hello: hello.clone() })
            .await
            .unwrap();
        assert!(matches!(wait_event(&mut driver_events).await, Event::Connected));
        let gap = rx.recv().await.expect("событие после gap");
        assert!(gap.seq > late_seq + 1, "потерянные события дают gap");
        buffer.push_back(gap.clone());
        assert!(
            drain_buffer(&mut buffer, &mut cursor).is_err(),
            "gap требует snapshot заново"
        );

        let (tx2, _rx2) = mpsc::channel(4);
        let mut refreshed = facade.snapshot(Some(tx2)).await.expect("refresh snapshot");
        assert_eq!(refreshed.cursor, gap.seq, "cursor snapshot дошёл до последнего emit");

        assert!(drain_buffer(&mut buffer, &mut refreshed.cursor).is_ok());

        shutdown_tx.send(()).expect("shutdown");
        let _ = run_handle.await;
        let _ = std::fs::remove_dir_all(&dir);
    }
}

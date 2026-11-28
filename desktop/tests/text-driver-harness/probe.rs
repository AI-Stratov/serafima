use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::Write;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{Value, json};
use tokio::sync::{broadcast, mpsc, oneshot};

use super::text::config::TextConfig;
use super::text::driver::{
    Command, CommitHookInfo, DriverCore, DriverHooks, Event, Read, SentHookInfo, WireHookInfo, run,
};
use super::text::store::{CommandState, Store};
use super::text::wire::Mode;
use super::text::wire::Mutation;

pub const SCENARIOS: [&str; 9] = [
    "basic",
    "ack-loss",
    "cancel-lifecycle",
    "resume",
    "blocked",
    "read-history",
    "storage-fail",
    "commit-cut",
    "lock-probe",
];

const WAIT: Duration = Duration::from_secs(10);

pub enum Flow {
    Done,
    Cut,
}

pub struct Evidence {
    path: PathBuf,
}

impl Clone for Evidence {
    fn clone(&self) -> Self {
        Evidence {
            path: self.path.clone(),
        }
    }
}

impl Evidence {
    pub fn open(evidence_dir: &Path, name: &str) -> Self {
        fs::create_dir_all(evidence_dir).expect("create evidence dir");
        let path = evidence_dir.join(format!("{name}.jsonl"));
        fs::write(&path, b"").expect("reset evidence file");
        Evidence { path }
    }

    pub fn write(&self, event: Value) {
        let line = event.to_string();
        println!("{line}");
        let mut f = OpenOptions::new()
            .append(true)
            .open(&self.path)
            .expect("open evidence file");
        writeln!(f, "{line}").expect("write evidence line");
        f.sync_all().expect("sync evidence line");
    }
}

fn check(ev: &Evidence, name: &str, detail: Value, ok: bool) -> Result<(), String> {
    ev.write(json!({ "event": name, "ok": ok, "detail": detail }));
    if ok {
        Ok(())
    } else {
        Err(format!("{name} failed: {detail}"))
    }
}

fn evidence_marker(evidence_dir: &Path, name: &str, marker: &str) -> Result<Value, String> {
    let path = evidence_dir.join(format!("{name}.jsonl"));
    let raw = fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    for line in raw.lines() {
        let value: Value = serde_json::from_str(line).map_err(|e| format!("{line}: {e}"))?;
        if value["event"] == marker {
            return Ok(value);
        }
    }
    Err(format!("{marker} не найден в {}", path.display()))
}

struct WireRow {
    op: &'static str,
    ok: bool,
    turn_id: Option<String>,
}

struct Ctx {
    ev: Evidence,
    config: TextConfig,
    state_dir: PathBuf,
    wire_log: Arc<Mutex<Vec<WireRow>>>,
    cut_on_send: Arc<AtomicBool>,
    cut_on_commit: Arc<AtomicBool>,
}

struct Session {
    commands: mpsc::Sender<Command>,
    events: broadcast::Receiver<Event>,
    shutdown: oneshot::Sender<()>,
    task: tokio::task::JoinHandle<()>,
}

impl Ctx {
    fn new(config: &TextConfig, state_dir: &Path, evidence_dir: &Path, name: &str) -> Self {
        let mut config = config.clone();
        config.data_dir = state_dir.to_path_buf();
        Ctx {
            ev: Evidence::open(evidence_dir, name),
            config,
            state_dir: state_dir.to_path_buf(),
            wire_log: Arc::new(Mutex::new(Vec::new())),
            cut_on_send: Arc::new(AtomicBool::new(false)),
            cut_on_commit: Arc::new(AtomicBool::new(false)),
        }
    }

    fn arm_cut(&self) {
        self.cut_on_send.store(true, Ordering::SeqCst);
    }

    fn arm_commit_cut(&self) {
        self.cut_on_commit.store(true, Ordering::SeqCst);
    }

    async fn start(&self) -> Result<Session, String> {
        let store = {
            let deadline = tokio::time::Instant::now() + Duration::from_secs(3);
            loop {
                match Store::open(&self.state_dir) {
                    Ok(store) => break store,
                    Err(e) if e.contains("занят") && tokio::time::Instant::now() < deadline => {
                        tokio::time::sleep(Duration::from_millis(50)).await;
                    }
                    Err(e) => return Err(e),
                }
            }
        };
        let log = Arc::clone(&self.wire_log);
        let ev = self.ev.clone();
        let cut = Arc::clone(&self.cut_on_send);
        let cut_commit = Arc::clone(&self.cut_on_commit);
        let (core, commands, commands_rx, events) = DriverCore::new(
            self.config.clone(),
            store,
            DriverHooks {
                on_wire: Some(Arc::new(move |info: &WireHookInfo| {
                    log.lock().unwrap().push(WireRow {
                        op: info.op,
                        ok: info.ok,
                        turn_id: info.turn_id.clone(),
                    });
                    ev.write(json!({
                        "event": "wire", "op": info.op, "ok": info.ok,
                        "input_id": info.input_id, "turn_id": info.turn_id,
                    }));
                })),
                on_sent: Some(Arc::new(move |sent: &SentHookInfo| {
                    cut.load(Ordering::SeqCst) && matches!(sent.op, "submit" | "cancel")
                })),
                on_commit: Some(Arc::new(move |commit: &CommitHookInfo| {
                    cut_commit.load(Ordering::SeqCst) && matches!(commit.op, "submit" | "cancel")
                })),
            },
        );
        let (shutdown, shutdown_rx) = oneshot::channel();
        let task = tokio::spawn(run(core, commands_rx, shutdown_rx));
        let mut diagnostics = events.resubscribe();
        let diag_ev = self.ev.clone();
        tokio::spawn(async move {
            loop {
                match diagnostics.recv().await {
                    Ok(Event::TerminalRemoveFailed { turn_id, reason }) => diag_ev
                        .write(json!({ "event": "terminal_remove_failed", "turn_id": turn_id, "reason": reason })),
                    Ok(Event::Stopped) | Err(_) => break,
                    Ok(_) => {}
                }
            }
        });
        Ok(Session {
            commands,
            events,
            shutdown,
            task,
        })
    }

    fn outbox(&self) -> Result<Vec<super::text::store::Command>, String> {
        Store::read_snapshot(&self.state_dir)
    }

    fn submit_rows(&self) -> usize {
        self.wire_log
            .lock()
            .unwrap()
            .iter()
            .filter(|row| row.op == "submit")
            .count()
    }
}

async fn wait_event(
    events: &mut broadcast::Receiver<Event>,
    timeout: Duration,
    pred: impl Fn(&Event) -> bool,
) -> Option<Event> {
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        let left = deadline.checked_duration_since(tokio::time::Instant::now())?;
        match tokio::time::timeout(left, events.recv()).await {
            Err(_) => return None,
            Ok(Err(broadcast::error::RecvError::Lagged(_))) => continue,
            Ok(Err(_)) => return None,
            Ok(Ok(event)) => {
                if pred(&event) {
                    return Some(event);
                }
            }
        }
    }
}

async fn wait_wire(ctx: &Ctx, pred: impl Fn(&WireRow) -> bool) -> Result<(), String> {
    let deadline = tokio::time::Instant::now() + WAIT;
    loop {
        if ctx.wire_log.lock().unwrap().iter().any(|row| pred(row)) {
            return Ok(());
        }
        if tokio::time::Instant::now() >= deadline {
            return Err("wire не увидел ожидаемого за отведённое время".into());
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

async fn connected(ev: &Evidence, session: &mut Session) -> Result<(), String> {
    match wait_event(&mut session.events, WAIT, |event| {
        matches!(
            event,
            Event::Connected | Event::HelloRejected { .. } | Event::Disconnected { .. }
        )
    })
    .await
    {
        Some(Event::Connected) => Ok(()),
        Some(Event::HelloRejected { reason }) | Some(Event::Disconnected { reason }) => {
            ev.write(json!({ "event": "handshake_rejected", "reason": reason }));
            Err(format!("handshake отклонён: {reason}"))
        }
        _ => Err("нет Connected за отведённое время".into()),
    }
}

async fn submit(session: &Session, conversation_id: &str, text: &str) -> Result<String, String> {
    let (tx, rx) = oneshot::channel();
    session
        .commands
        .send(Command::Submit {
            conversation_id: conversation_id.into(),
            text: text.into(),
            mode: Mode::Queued,
            target_turn_id: None,
            reply: tx,
        })
        .await
        .map_err(|_| "driver остановлен")?;
    rx.await.map_err(|_| "driver не ответил")?
}

fn receipt_ok(local_id: &str, receipt: &Value) -> Result<(), String> {
    for key in [
        "conversation_id",
        "input_id",
        "turn_id",
        "accepted_seq",
        "requested_mode",
        "effective_mode",
        "result",
    ] {
        if receipt.get(key).is_none() {
            return Err(format!("{local_id}: в receipt нет {key}"));
        }
    }
    Ok(())
}

async fn wait_confirmed(session: &mut Session, local_id: &str) -> Result<Value, String> {
    match wait_event(&mut session.events, WAIT, |event| {
        matches!(event, Event::Confirmed { local_id: id, .. } if id == local_id)
            || matches!(event, Event::Blocked { local_id: id, .. } if id == local_id)
            || matches!(event, Event::TransientError { local_id: id, .. } if id == local_id)
    })
    .await
    {
        Some(Event::Confirmed { receipt, .. }) => Ok(receipt),
        Some(other) => Err(format!("{local_id}: ожидание Confirmed получило {other:?}")),
        None => Err(format!("{local_id}: Confirmed не пришёл")),
    }
}

async fn wait_confirmed_each(session: &mut Session, ids: &[&str]) -> Result<Vec<Value>, String> {
    let mut wait = ids.to_vec();
    let mut receipts: Vec<Value> = Vec::new();
    while let Some(next) = wait.first().copied() {
        match wait_event(&mut session.events, WAIT, |event| {
            wait.iter().any(|id| {
                matches!(event, Event::Confirmed { local_id: id2, .. } if id2 == id)
                    || matches!(event, Event::Blocked { local_id: id2, .. } if id2 == id)
                    || matches!(event, Event::TransientError { local_id: id2, .. } if id2 == id)
            })
        })
        .await
        {
            Some(Event::Confirmed { local_id, receipt }) => {
                receipts.push(receipt.clone());
                wait.retain(|id| id != &local_id);
            }
            Some(other) => return Err(format!("{next}: ожидание Confirmed получило {other:?}")),
            None => return Err(format!("{next}: Confirmed не пришёл")),
        }
    }
    Ok(receipts)
}

async fn read_once(session: &Session, read: Read) -> Result<super::text::driver::ReadResult, String> {
    let (tx, rx) = oneshot::channel();
    session
        .commands
        .send(Command::Read { read, reply: tx })
        .await
        .map_err(|_| "driver остановлен")?;
    tokio::time::timeout(WAIT, rx)
        .await
        .map_err(|_| "read не завершился")?
        .map_err(|_| "driver не ответил")?
}

async fn discard(session: &Session, local_id: &str) -> Result<(), String> {
    let (tx, rx) = oneshot::channel();
    session
        .commands
        .send(Command::Discard {
            local_id: local_id.into(),
            reply: tx,
        })
        .await
        .map_err(|_| "driver остановлен")?;
    tokio::time::timeout(WAIT, rx)
        .await
        .map_err(|_| "discard не завершился")?
        .map_err(|_| "driver не ответил")?
        .map_err(|e| format!("discard {local_id}: {e}"))
}

async fn stop(session: Session) {
    let _ = session.shutdown.send(());
    let _ = tokio::time::timeout(Duration::from_secs(2), session.task).await;
}

async fn basic(ctx: &Ctx) -> Result<(), String> {
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let local_id = submit(&session, "conv-1", "привет").await?;
    let receipt = wait_confirmed(&mut session, &local_id).await?;
    receipt_ok(&local_id, &receipt)?;
    let turn_id = receipt["turn_id"].as_str().ok_or("receipt без turn_id")?.to_string();
    check(
        &ctx.ev,
        "confirmed",
        json!({ "local_id": local_id, "turn_id": turn_id, "result": receipt["result"] }),
        receipt["result"] == "queued",
    )?;
    let read = read_once(
        &session,
        Read::Get {
            conversation_id: "conv-1".into(),
            turn_id: turn_id.clone(),
        },
    )
    .await?;
    check(
        &ctx.ev,
        "read_back",
        json!({ "entries": read.entries.len(), "turn_id": read.entries.first().map(|e| e.turn_id.clone()) }),
        read.entries.len() == 1 && read.entries[0].turn_id == turn_id,
    )?;
    let rows = ctx.outbox()?;
    check(
        &ctx.ev,
        "outbox_confirmed",
        json!({ "rows": rows.len(), "state": format!("{:?}", rows.first().map(|c| c.state)) }),
        rows.len() == 1 && rows[0].state == CommandState::Confirmed,
    )?;
    stop(session).await;
    Ok(())
}

async fn ack_loss(ctx: &Ctx, phase: Option<&str>, evidence_dir: &Path) -> Result<Flow, String> {
    if phase == Some("cut") {
        ctx.arm_cut();
        let mut session = ctx.start().await?;
        connected(&ctx.ev, &mut session).await?;
        let local_id = submit(&session, "conv-1", "ack потеряется").await?;
        wait_event(&mut session.events, WAIT, |event| matches!(event, Event::Stopped))
            .await
            .ok_or("driver не остановился после cut")?;
        let input_id = ctx
            .outbox()?
            .into_iter()
            .find(|row| row.local_id == local_id)
            .and_then(|row| match row.mutation {
                Mutation::Submit { input_id, .. } => Some(input_id),
                _ => None,
            })
            .ok_or("cut-строки нет в durable outbox")?;
        ctx.ev
            .write(json!({ "event": "cut", "local_id": local_id, "input_id": input_id }));
        return Ok(Flow::Cut);
    }
    let marker = evidence_marker(evidence_dir, "ack-loss.cut", "cut")?;
    let input_id = marker["input_id"].as_str().ok_or("cut без input_id")?.to_string();
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let receipt = wait_confirmed(&mut session, "local-1").await?;
    check(
        &ctx.ev,
        "same_input_replayed",
        json!({ "input_id": input_id, "receipt_input_id": receipt["input_id"] }),
        receipt["input_id"] == input_id.as_str(),
    )?;
    let rows = ctx.outbox()?;
    check(
        &ctx.ev,
        "single_row_confirmed",
        json!({ "rows": rows.len(), "input_id": rows.first().and_then(|c| match &c.mutation {
            Mutation::Submit { input_id, .. } => Some(input_id.clone()),
            _ => None,
        })}),
        rows.len() == 1
            && rows[0].state == CommandState::Confirmed
            && matches!(&rows[0].mutation, Mutation::Submit { input_id, .. } if input_id == input_id.as_str()),
    )?;
    check(
        &ctx.ev,
        "no_extra_submits",
        json!({ "submit_rows": ctx.submit_rows() }),
        ctx.submit_rows() == 1,
    )?;
    stop(session).await;
    Ok(Flow::Done)
}

async fn resume(ctx: &Ctx, phase: Option<&str>, evidence_dir: &Path) -> Result<Flow, String> {
    if phase == Some("cut") {
        ctx.arm_cut();
        let mut session = ctx.start().await?;
        connected(&ctx.ev, &mut session).await?;
        let local_id = submit(&session, "conv-1", "долежит до запуска").await?;
        wait_event(&mut session.events, WAIT, |event| matches!(event, Event::Stopped))
            .await
            .ok_or("driver не остановился после cut")?;
        let input_id = ctx
            .outbox()?
            .into_iter()
            .find(|row| row.local_id == local_id)
            .and_then(|row| match row.mutation {
                Mutation::Submit { input_id, .. } => Some(input_id),
                _ => None,
            })
            .ok_or("cut-строки нет в durable outbox")?;
        ctx.ev
            .write(json!({ "event": "durable", "local_id": local_id, "input_id": input_id }));
        return Ok(Flow::Cut);
    }
    let marker = evidence_marker(evidence_dir, "resume.cut", "durable")?;
    let input_id = marker["input_id"].as_str().ok_or("cut без input_id")?.to_string();
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let receipt = wait_confirmed(&mut session, "local-1").await?;
    check(
        &ctx.ev,
        "durable_replayed",
        json!({ "input_id": input_id, "receipt_input_id": receipt["input_id"] }),
        receipt["input_id"] == input_id.as_str(),
    )?;
    let rows = ctx.outbox()?;
    check(
        &ctx.ev,
        "outbox_confirmed",
        json!({ "rows": rows.len() }),
        rows.len() == 1 && rows[0].state == CommandState::Confirmed,
    )?;
    stop(session).await;
    Ok(Flow::Done)
}

async fn cancel_priority(ctx: &Ctx) -> Result<(), String> {
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let first = submit(&session, "conv-1", "первый").await?;
    let receipt = wait_confirmed(&mut session, &first).await?;
    let turn_id = receipt["turn_id"].as_str().ok_or("receipt без turn_id")?.to_string();

    let second = submit(&session, "conv-1", "второй").await?;
    let (tx, rx) = oneshot::channel();
    session
        .commands
        .send(Command::Cancel {
            conversation_id: "conv-1".into(),
            turn_id: turn_id.clone(),
            reply: tx,
        })
        .await
        .map_err(|_| "driver остановлен")?;
    let cancel_local = rx.await.map_err(|_| "driver не ответил")??;

    wait_confirmed_each(&mut session, &[&second, &cancel_local]).await?;
    wait_wire(ctx, |row| {
        row.op == "get" && row.turn_id.as_deref() == Some(turn_id.as_str())
    })
    .await?;
    let log = ctx.wire_log.lock().unwrap();
    let cancel_pos = log.iter().position(|row| row.op == "cancel" && row.ok);
    let get_pos = log
        .iter()
        .position(|row| row.op == "get" && row.turn_id.as_deref() == Some(turn_id.as_str()));
    drop(log);
    let cancel_pos = cancel_pos.ok_or("cancel не подтвердился на wire")?;
    let get_pos = get_pos.ok_or("terminal read не делался по отменённому turn")?;
    check(
        &ctx.ev,
        "cancel_lane_worked",
        json!({ "cancel_pos": cancel_pos, "terminal_read_pos": get_pos }),
        cancel_pos < get_pos,
    )?;
    match wait_event(&mut session.events, WAIT, |event| {
        matches!(event, Event::Deleted { .. })
    })
    .await
    {
        Some(Event::Deleted { local_id }) => {
            check(&ctx.ev, "cancelled_turn_deleted", json!({ "local_id": local_id }), true)?;
        }
        _ => return Err("cancelled turn не удалён после terminal read".into()),
    }

    let deadline = tokio::time::Instant::now() + Duration::from_secs(8);
    loop {
        let rows = ctx.outbox()?;
        if rows.iter().all(|row| row.local_id != first) {
            check(
                &ctx.ev,
                "cancelled_turn_left_outbox",
                json!({ "local_id": first, "rows": rows.len() }),
                true,
            )?;
            break;
        }
        if tokio::time::Instant::now() >= deadline {
            check(
                &ctx.ev,
                "cancelled_turn_left_outbox",
                json!({ "local_id": first, "rows": rows.len() }),
                false,
            )?;
            return Err("строка отменённого turn не удалена".into());
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    stop(session).await;
    Ok(())
}

async fn blocked(ctx: &Ctx) -> Result<(), String> {
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let bad = submit(&session, "нет-такого", "пройдёт мимо").await?;
    match wait_event(
        &mut session.events,
        WAIT,
        |event| matches!(event, Event::Blocked { local_id, .. } if local_id == &bad),
    )
    .await
    {
        Some(Event::Blocked { error, .. }) => {
            check(&ctx.ev, "blocked_event", json!({ "error": error }), true)?;
        }
        _ => return Err("permanent error не перевёл строку в blocked".into()),
    }
    let rows = ctx.outbox()?;
    let row = rows
        .iter()
        .find(|row| row.local_id == bad)
        .ok_or("blocked строка пропала")?;
    check(
        &ctx.ev,
        "outbox_blocked",
        json!({ "state": format!("{:?}", row.state), "error": row.error }),
        row.state == CommandState::Blocked && row.error.is_some(),
    )?;

    let next = submit(&session, "нет-такого", "следом за blocked").await?;
    let before = ctx.submit_rows();
    tokio::time::sleep(Duration::from_millis(1500)).await;
    check(
        &ctx.ev,
        "blocked_head_stops_fifo",
        json!({ "submits_before": before, "submits_after": ctx.submit_rows() }),
        ctx.submit_rows() == before,
    )?;

    discard(&session, &bad).await?;
    match wait_event(
        &mut session.events,
        WAIT,
        |event| matches!(event, Event::Blocked { local_id, .. } if local_id == &next),
    )
    .await
    {
        Some(Event::Blocked { .. }) => {
            check(&ctx.ev, "after_discard_released", json!({ "local_id": next }), true)?;
        }
        _ => return Err("после discard blocked head следующий submit не ушёл".into()),
    }
    let rows = ctx.outbox()?;
    let a2 = rows
        .iter()
        .find(|row| row.local_id == next)
        .ok_or("строка next пропала")?;
    check(
        &ctx.ev,
        "outbox_states",
        json!({ "states": rows.iter().map(|row| format!("{:?}", row.state)).collect::<Vec<_>>() }),
        rows.len() == 1 && a2.state == CommandState::Blocked,
    )?;
    stop(session).await;
    Ok(())
}

async fn read_history(ctx: &Ctx) -> Result<(), String> {
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let first = submit(&session, "conv-1", "раз").await?;
    let first_receipt = wait_confirmed(&mut session, &first).await?;
    let second = submit(&session, "conv-1", "два").await?;
    let second_receipt = wait_confirmed(&mut session, &second).await?;
    let first_turn = first_receipt["turn_id"].as_str().ok_or("нет turn_id")?.to_string();
    let second_turn = second_receipt["turn_id"].as_str().ok_or("нет turn_id")?.to_string();

    let history = read_once(
        &session,
        Read::History {
            conversation_id: "conv-1".into(),
            before_seq: None,
            limit: 10,
        },
    )
    .await?;
    check(
        &ctx.ev,
        "history_ascending",
        json!({
            "entries": history.entries.iter().map(|e| e.turn_id.clone()).collect::<Vec<_>>(),
            "next_before_seq": history.next_before_seq,
        }),
        history.entries.len() == 2
            && history.entries[0].turn_id == first_turn
            && history.entries[1].turn_id == second_turn
            && history.next_before_seq.is_none(),
    )?;
    let page = read_once(
        &session,
        Read::History {
            conversation_id: "conv-1".into(),
            before_seq: Some(2),
            limit: 10,
        },
    )
    .await?;
    check(
        &ctx.ev,
        "history_page",
        json!({ "entries": page.entries.iter().map(|e| e.turn_id.clone()).collect::<Vec<_>>() }),
        page.entries.len() == 1 && page.entries[0].turn_id == first_turn,
    )?;
    let got = read_once(
        &session,
        Read::Get {
            conversation_id: "conv-1".into(),
            turn_id: first_turn.clone(),
        },
    )
    .await?;
    check(
        &ctx.ev,
        "get_turn",
        json!({ "turn_id": got.entries.first().map(|e| e.turn_id.clone()) }),
        got.entries.len() == 1 && got.entries[0].turn_id == first_turn,
    )?;
    stop(session).await;
    Ok(())
}

async fn storage_fail(ctx: &Ctx) -> Result<(), String> {
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;

    let mut perms = fs::metadata(&ctx.state_dir)
        .map_err(|e| format!("metadata: {e}"))?
        .permissions();
    perms.set_mode(0o555);
    fs::set_permissions(&ctx.state_dir, perms.clone()).map_err(|e| format!("read-only: {e}"))?;
    let text = "не переживёт сбой записи";
    let outcome = submit(&session, "conv-1", text).await;
    perms.set_mode(0o755);
    fs::set_permissions(&ctx.state_dir, perms).map_err(|e| format!("restore: {e}"))?;
    let Err(error) = outcome else {
        return Err("submit при сбое записи outbox должен вернуть Err".into());
    };
    check(
        &ctx.ev,
        "append_failed",
        json!({ "error": error }),
        !error.trim().is_empty(),
    )?;
    check(
        &ctx.ev,
        "wire_clean",
        json!({ "submit_rows": ctx.submit_rows() }),
        ctx.submit_rows() == 0,
    )?;
    let rows = ctx.outbox()?;
    check(&ctx.ev, "outbox_empty", json!({ "rows": rows.len() }), rows.is_empty())?;
    let local_id = submit(&session, "conv-1", text).await?;
    let receipt = wait_confirmed(&mut session, &local_id).await?;
    check(
        &ctx.ev,
        "resubmit_confirmed",
        json!({ "local_id": local_id, "input_id": receipt["input_id"] }),
        true,
    )?;
    let rows = ctx.outbox()?;
    check(
        &ctx.ev,
        "outbox_single_confirmed",
        json!({ "rows": rows.len(), "state": format!("{:?}", rows.first().map(|c| c.state)) }),
        rows.len() == 1 && rows[0].state == CommandState::Confirmed,
    )?;
    stop(session).await;
    Ok(())
}

async fn commit_cut(ctx: &Ctx, phase: Option<&str>, evidence_dir: &Path) -> Result<Flow, String> {
    if phase == Some("cut") {
        ctx.arm_commit_cut();
        let mut session = ctx.start().await?;
        connected(&ctx.ev, &mut session).await?;
        let local_id = submit(&session, "conv-1", "переживёт рестарт").await?;
        wait_event(&mut session.events, WAIT, |event| matches!(event, Event::Stopped))
            .await
            .ok_or("driver не остановился после commit-cut")?;
        check(
            &ctx.ev,
            "no_wire_before_cut",
            json!({ "submit_rows": ctx.submit_rows() }),
            ctx.submit_rows() == 0,
        )?;
        let rows = ctx.outbox()?;
        let row = rows
            .iter()
            .find(|row| row.local_id == local_id)
            .ok_or("cut-строки нет в durable outbox")?;
        let input_id = match &row.mutation {
            Mutation::Submit { input_id, .. } => input_id.clone(),
            _ => return Err("в outbox не submit".into()),
        };
        check(
            &ctx.ev,
            "durable_pending",
            json!({ "rows": rows.len(), "state": format!("{:?}", row.state), "input_id": input_id }),
            rows.len() == 1 && row.state == CommandState::Pending,
        )?;
        ctx.ev
            .write(json!({ "event": "cut", "local_id": local_id, "input_id": input_id }));
        return Ok(Flow::Cut);
    }
    let marker = evidence_marker(evidence_dir, "commit-cut.cut", "cut")?;
    let input_id = marker["input_id"].as_str().ok_or("cut без input_id")?.to_string();
    let mut session = ctx.start().await?;
    connected(&ctx.ev, &mut session).await?;
    let receipt = wait_confirmed(&mut session, "local-1").await?;
    check(
        &ctx.ev,
        "pending_replayed",
        json!({ "input_id": input_id, "receipt_input_id": receipt["input_id"] }),
        receipt["input_id"] == input_id.as_str(),
    )?;
    let rows = ctx.outbox()?;
    check(
        &ctx.ev,
        "outbox_confirmed",
        json!({ "rows": rows.len() }),
        rows.len() == 1 && rows[0].state == CommandState::Confirmed,
    )?;
    check(
        &ctx.ev,
        "single_replay_submit",
        json!({ "submit_rows": ctx.submit_rows() }),
        ctx.submit_rows() == 1,
    )?;
    stop(session).await;
    Ok(Flow::Done)
}

pub async fn run_scenario(
    config: &TextConfig,
    state_dir: &Path,
    evidence_dir: &Path,
    scenario: &str,
    phase: Option<&str>,
) -> Result<Flow, String> {
    match scenario {
        "basic" => basic(&Ctx::new(config, state_dir, evidence_dir, scenario))
            .await
            .map(|()| Flow::Done),
        "ack-loss" => {
            let name = match phase {
                Some(phase) => format!("{scenario}.{phase}"),
                None => scenario.to_string(),
            };
            ack_loss(&Ctx::new(config, state_dir, evidence_dir, &name), phase, evidence_dir).await
        }
        "resume" => {
            let name = match phase {
                Some(phase) => format!("{scenario}.{phase}"),
                None => scenario.to_string(),
            };
            resume(&Ctx::new(config, state_dir, evidence_dir, &name), phase, evidence_dir).await
        }
        "cancel-lifecycle" => cancel_priority(&Ctx::new(config, state_dir, evidence_dir, scenario))
            .await
            .map(|()| Flow::Done),
        "blocked" => blocked(&Ctx::new(config, state_dir, evidence_dir, scenario))
            .await
            .map(|()| Flow::Done),
        "read-history" => read_history(&Ctx::new(config, state_dir, evidence_dir, scenario))
            .await
            .map(|()| Flow::Done),
        "storage-fail" => storage_fail(&Ctx::new(config, state_dir, evidence_dir, scenario))
            .await
            .map(|()| Flow::Done),
        "commit-cut" => {
            let name = match phase {
                Some(phase) => format!("{scenario}.{phase}"),
                None => scenario.to_string(),
            };
            commit_cut(&Ctx::new(config, state_dir, evidence_dir, &name), phase, evidence_dir).await
        }
        other => Err(format!("сценарий {other} не обслуживается этим модулем")),
    }
}

pub struct CliArgs {
    pub config: PathBuf,
    pub state_dir: PathBuf,
    pub evidence_dir: PathBuf,
    pub scenario: String,
    pub phase: Option<String>,
}

fn file_mode(path: &Path) -> u32 {
    fs::metadata(path).expect("stat file").permissions().mode() & 0o777
}

fn atomic_write_0600(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "path has no parent"))?;
    let name = path
        .file_name()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "path has no file name"))?;
    let tmp = dir.join(format!(".{}.tmp", name.to_string_lossy()));
    let mut f = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)?;
    f.write_all(bytes)?;
    f.sync_all()?;
    drop(f);
    fs::rename(&tmp, path)?;
    let parent = File::open(dir)?;
    parent.sync_all()?;
    Ok(())
}

fn lock_probe(args: &CliArgs) -> Result<(), String> {
    let ev = Evidence::open(&args.evidence_dir, "lock-probe");
    fs::create_dir_all(&args.state_dir).map_err(|e| format!("create state dir: {e}"))?;
    ev.write(json!({
        "event": "start",
        "scenario": "lock-probe",
        "state_dir": args.state_dir.display().to_string(),
        "evidence_dir": args.evidence_dir.display().to_string(),
    }));

    let outbox = args.state_dir.join("text-outbox.json");
    let payload = br#"{"kind":"text-outbox","version":1,"note":"d0 lock-probe payload"}"#.to_vec();
    match atomic_write_0600(&outbox, &payload) {
        Ok(()) => check(
            &ev,
            "atomic_write",
            json!({ "path": outbox.display().to_string(), "bytes": payload.len() }),
            true,
        )?,
        Err(e) => {
            return check(
                &ev,
                "atomic_write",
                json!({ "path": outbox.display().to_string(), "error": e.to_string() }),
                false,
            );
        }
    }

    let read_back = fs::read(&outbox).map_err(|e| format!("read back: {e}"))?;
    check(
        &ev,
        "content_readback",
        json!({ "bytes": read_back.len() }),
        read_back == payload,
    )?;
    check(
        &ev,
        "file_mode_0600",
        json!({ "mode": format!("{:o}", file_mode(&outbox)) }),
        file_mode(&outbox) == 0o600,
    )?;

    let lock_path = args.state_dir.join("text-client.lock");
    let f1 = OpenOptions::new()
        .write(true)
        .create(true)
        .mode(0o600)
        .open(&lock_path)
        .map_err(|e| format!("open lock file: {e}"))?;
    match f1.try_lock() {
        Ok(()) => check(&ev, "first_try_lock", json!({ "acquired": true }), true)?,
        Err(e) => {
            return check(
                &ev,
                "first_try_lock",
                json!({ "acquired": false, "error": e.to_string() }),
                false,
            );
        }
    }

    let f2 = File::options()
        .write(true)
        .create(true)
        .mode(0o600)
        .open(&lock_path)
        .map_err(|e| format!("reopen lock file: {e}"))?;
    match f2.try_lock() {
        Err(TryLockError::WouldBlock) => check(&ev, "second_try_lock", json!({ "refused": "WouldBlock" }), true)?,
        Err(e) => {
            return check(
                &ev,
                "second_try_lock",
                json!({ "refused": false, "error": e.to_string() }),
                false,
            );
        }
        Ok(()) => return check(&ev, "second_try_lock", json!({ "refused": false }), false),
    }

    drop(f1);
    match f2.try_lock() {
        Ok(()) => check(&ev, "second_try_lock_after_release", json!({ "acquired": true }), true)?,
        Err(e) => {
            return check(
                &ev,
                "second_try_lock_after_release",
                json!({ "acquired": false, "error": e.to_string() }),
                false,
            );
        }
    }
    drop(f2);

    check(
        &ev,
        "lock_file_kept",
        json!({ "path": lock_path.display().to_string(), "mode": format!("{:o}", file_mode(&lock_path)) }),
        lock_path.is_file() && file_mode(&lock_path) == 0o600,
    )?;

    ev.write(json!({ "event": "probe_done", "scenario": "lock-probe", "result": "pass" }));
    Ok(())
}

pub async fn run_cli(args: &CliArgs) -> Result<Flow, String> {
    let config = TextConfig::load(&args.config)?;
    let state_dir = &args.state_dir;
    fs::create_dir_all(state_dir).map_err(|e| format!("create state dir: {e}"))?;
    if args.scenario == "lock-probe" {
        return lock_probe(args).map(|()| Flow::Done);
    }
    if args.phase.is_some() && !matches!(args.scenario.as_str(), "ack-loss" | "resume" | "commit-cut") {
        return Err(format!(
            "--phase поддержан только для ack-loss, resume и commit-cut, не {}",
            args.scenario
        ));
    }
    let ev = Evidence::open(&args.evidence_dir, &format!("{}.start", args.scenario));
    ev.write(json!({
        "event": "start",
        "scenario": args.scenario,
        "phase": args.phase,
        "server_id": config.server_id,
        "url": config.url,
    }));
    let result = run_scenario(
        &config,
        state_dir,
        &args.evidence_dir,
        &args.scenario,
        args.phase.as_deref(),
    )
    .await;
    let ev = Evidence::open(&args.evidence_dir, &format!("{}.done", args.scenario));
    match &result {
        Ok(Flow::Cut) => ev.write(json!({ "event": "probe_done", "result": "cut" })),
        Ok(Flow::Done) => ev.write(json!({ "event": "probe_done", "result": "pass" })),
        Err(e) => ev.write(json!({ "event": "probe_done", "result": "fail", "error": e })),
    }
    result
}

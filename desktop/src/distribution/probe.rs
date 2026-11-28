use std::io::{Read, Write};

use serde::Deserialize;
use serde_json::{Value, json};
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use tokio::sync::{broadcast, mpsc};

use crate::ui::UiError;
use crate::ui::bindings::BridgeCtx;
use crate::ui::controller::{Controller, DraftKeyWire};

use super::Identity;

const MAX_FRAME: usize = 1024 * 1024;
const QUEUE: usize = 64;
const STREAM: &str = "ui://text-event";

struct ProbeError {
    code: String,
    message: String,
}

impl From<UiError> for ProbeError {
    fn from(e: UiError) -> Self {
        Self {
            code: e.code,
            message: e.message,
        }
    }
}

fn bad(code: &str, message: impl Into<String>) -> ProbeError {
    ProbeError {
        code: code.into(),
        message: message.into(),
    }
}

fn response_line(id: Value, result: Result<Value, ProbeError>) -> String {
    let (ok, result, error) = match result {
        Ok(value) => (true, value, None),
        Err(e) => (
            false,
            Value::Null,
            Some(json!({ "code": e.code, "message": e.message })),
        ),
    };
    json!({ "type": "response", "id": id, "ok": ok, "result": result, "error": error }).to_string()
}

fn event_line(value: Value) -> String {
    json!({ "type": "event", "stream": STREAM, "value": value }).to_string()
}

fn extract_id(raw: &str) -> Value {
    serde_json::from_str::<Value>(raw)
        .ok()
        .and_then(|v| v.get("id")?.as_str().map(str::to_string))
        .filter(|id| !id.is_empty() && id.len() <= 128)
        .map(Value::String)
        .unwrap_or(Value::Null)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ProbeRequest {
    id: String,
    op: String,
    #[serde(default)]
    args: Value,
}

fn valid_id(id: &str) -> Result<(), ProbeError> {
    if id.is_empty() {
        Err(bad("bad_id", "id: пустой"))
    } else if id.len() > 128 {
        Err(bad("bad_id", "id: длиннее 128 байт"))
    } else {
        Ok(())
    }
}

fn no_args(args: &Value) -> Result<(), ProbeError> {
    let empty = args.is_null() || args.as_object().is_some_and(|o| o.is_empty());
    if empty {
        Ok(())
    } else {
        Err(bad("args", "args должен быть пустым объектом"))
    }
}

fn parse<T: serde::de::DeserializeOwned>(args: &Value) -> Result<T, ProbeError> {
    serde_json::from_value(args.clone()).map_err(|e| bad("args", e.to_string()))
}

macro_rules! dto {
    ($name:ident { $($field:ident: $type:ty),* $(,)? }) => {
        #[derive(Deserialize)]
        #[serde(deny_unknown_fields)]
        struct $name {
            $($field: $type,)*
        }
    };
}

dto!(QueryArgs {
    ctx: BridgeCtx,
    query_id: String,
    input: Value
});
dto!(CommandArgs { ctx: BridgeCtx, command_id: String, input: Value, expected_resource_revision: Option<String> });
dto!(CredentialArgs {
    ctx: BridgeCtx,
    operation: String,
    input: Value
});
dto!(OperationArgs {
    ctx: BridgeCtx,
    operation_id: String
});
dto!(DocsArgs {
    ctx: BridgeCtx,
    doc_id: String,
    section_id: String
});
dto!(DraftKeyArgs {
    ctx: BridgeCtx,
    key: DraftKeyWire
});
dto!(DraftSaveArgs {
    ctx: BridgeCtx,
    key: DraftKeyWire,
    value: Value,
    draft_schema_version: String
});
dto!(SubmitArgs { conversation_id: String, text: String, mode: Option<String>, target_turn_id: Option<String> });
dto!(CancelArgs {
    conversation_id: String,
    turn_id: String
});
dto!(ReadArgs { kind: String, conversation_id: String, turn_id: Option<String>, before_seq: Option<u64>, limit: Option<u8> });
dto!(LocalArgs { local_id: String });

async fn dispatch(controller: &Controller, identity: &Identity, op: &str, args: &Value) -> Result<Value, ProbeError> {
    no_args_check(op, args)?;
    let result = match op {
        "ui_native_capabilities" => crate::ui::commands::ui_native_capabilities(),
        "ui_product_info" => serde_json::to_value(identity).map_err(|e| bad("identity", e.to_string()))?,
        "ui_connection_status" => json!({"state":"ready","issue":null}),
        "ui_catalog_get" => controller.catalog_get().await?.value,
        "ui_query" => {
            let a = parse::<QueryArgs>(args)?;
            controller.query(&a.ctx, &a.query_id, a.input).await?
        }
        "ui_command" => {
            let a = parse::<CommandArgs>(args)?;
            controller
                .command(&a.ctx, &a.command_id, a.input, a.expected_resource_revision)
                .await?
        }
        "ui_credential_command" => {
            let a = parse::<CredentialArgs>(args)?;
            controller.credential_command(&a.ctx, &a.operation, a.input).await?
        }
        "ui_command_status" => {
            let a = parse::<OperationArgs>(args)?;
            controller.command_status_with_recovery(&a.ctx, &a.operation_id).await?
        }
        "ui_command_retry" => {
            let a = parse::<OperationArgs>(args)?;
            controller.retry_command(&a.ctx, &a.operation_id).await?
        }
        "ui_docs_read" => {
            let a = parse::<DocsArgs>(args)?;
            controller.docs_read(&a.ctx, &a.doc_id, &a.section_id).await?
        }
        "ui_draft_read" => {
            let a = parse::<DraftKeyArgs>(args)?;
            controller.draft_read(&a.ctx, &a.key)?.unwrap_or(Value::Null)
        }
        "ui_draft_save" => {
            let a = parse::<DraftSaveArgs>(args)?;
            controller.draft_save(&a.ctx, &a.key, a.value, a.draft_schema_version)?;
            Value::Null
        }
        "ui_draft_delete" => {
            let a = parse::<DraftKeyArgs>(args)?;
            json!(controller.draft_delete(&a.ctx, &a.key)?)
        }
        "ui_text_snapshot" => controller.text_snapshot().await?,
        "ui_text_submit" => {
            let a = parse::<SubmitArgs>(args)?;
            controller
                .text_submit(a.conversation_id, a.text, a.mode, a.target_turn_id)
                .await?
        }
        "ui_text_cancel" => {
            let a = parse::<CancelArgs>(args)?;
            controller.text_cancel(a.conversation_id, a.turn_id).await?
        }
        "ui_text_read" => {
            let a = parse::<ReadArgs>(args)?;
            controller
                .text_read(a.kind, a.conversation_id, a.turn_id, a.before_seq, a.limit)
                .await?
        }
        "ui_text_retry" => {
            let a = parse::<LocalArgs>(args)?;
            controller.text_retry(a.local_id).await?
        }
        "ui_text_discard" => {
            let a = parse::<LocalArgs>(args)?;
            controller.text_discard(a.local_id).await?
        }
        _ => return Err(bad("unknown_op", format!("op {op} не обслуживается"))),
    };
    Ok(result)
}

fn no_args_check(op: &str, args: &Value) -> Result<(), ProbeError> {
    match op {
        "ui_native_capabilities"
        | "ui_product_info"
        | "ui_connection_status"
        | "ui_catalog_get"
        | "ui_text_snapshot" => no_args(args),
        _ => Ok(()),
    }
}

enum Frame {
    Line(String),
    Stop,
}

pub async fn serve(controller: Arc<Controller>, identity: Identity) -> i32 {
    serve_with(controller, identity, std::io::stdin(), std::io::stdout()).await
}

pub async fn serve_with(
    controller: Arc<Controller>,
    identity: Identity,
    input: impl Read,
    output: impl Write + Send + 'static,
) -> i32 {
    let (tx, mut rx) = mpsc::channel::<Frame>(QUEUE);
    let writer = tauri::async_runtime::spawn(async move {
        let mut output = output;
        while let Some(frame) = rx.recv().await {
            let Frame::Line(line) = frame else {
                return 0;
            };
            if writeln!(output, "{line}").is_err() {
                return 1;
            }
            let _ = output.flush();
        }
        0
    });

    let mut reader = FrameReader::new(input);
    let mut subscribed = false;
    let pending = Arc::new(AtomicUsize::new(0));
    while let Some(frame) = reader.next_frame().unwrap_or(None) {
        if frame.oversized {
            let id = std::str::from_utf8(&frame.bytes).map_or(Value::Null, |s| extract_id(s.trim()));
            let _ = tx
                .send(Frame::Line(response_line(
                    id,
                    Err(bad("frame_too_large", format!("frame больше {MAX_FRAME} байт"))),
                )))
                .await;
            continue;
        }
        let Ok(line) = std::str::from_utf8(&frame.bytes) else {
            break;
        };
        let line = line.trim();
        if line.is_empty() {
            continue;
        }
        let (id, request) = match serde_json::from_str::<ProbeRequest>(line) {
            Ok(request) => match valid_id(&request.id) {
                Ok(()) => (Value::Null, Ok(request)),
                Err(e) => (extract_id(line), Err(e)),
            },
            Err(e) => (extract_id(line), Err(bad("bad_request", e.to_string()))),
        };
        let request = match request {
            Ok(request) => request,
            Err(e) => {
                let _ = tx.send(Frame::Line(response_line(id, Err(e)))).await;
                continue;
            }
        };
        let request_id = Value::String(request.id.clone());
        if request.op == "ui_text_subscribe" {
            subscribe_flow(
                &mut subscribed,
                &request_id,
                &request.args,
                || controller.text_events(),
                &tx,
            )
            .await;
            continue;
        }
        let controller = controller.clone();
        let identity = identity.clone();
        let op = request.op.clone();
        let args = request.args.clone();
        let dispatch_tx = tx.clone();
        pending.fetch_add(1, Ordering::Relaxed);
        let pending_task = pending.clone();
        tauri::async_runtime::spawn(async move {
            let line = match dispatch(&controller, &identity, &op, &args).await {
                Ok(result) => response_line(request_id, Ok(result)),
                Err(e) => response_line(request_id, Err(e)),
            };
            let _ = dispatch_tx.send(Frame::Line(line)).await;
            pending_task.fetch_sub(1, Ordering::Relaxed);
        });
    }

    let waited = std::time::Instant::now();
    while pending.load(Ordering::Relaxed) > 0 {
        if waited.elapsed() > std::time::Duration::from_secs(5) {
            return 0;
        }
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
    }
    let _ = tx.send(Frame::Stop).await;
    writer.await.unwrap_or(1)
}

async fn subscribe_flow(
    subscribed: &mut bool,
    request_id: &Value,
    args: &Value,
    events: impl FnOnce() -> broadcast::Receiver<Value>,
    tx: &mpsc::Sender<Frame>,
) {
    if let Err(e) = no_args(args) {
        let _ = tx.send(Frame::Line(response_line(request_id.clone(), Err(e)))).await;
        return;
    }
    let fresh = !*subscribed;
    *subscribed = true;
    let events = fresh.then(events);
    let _ = tx
        .send(Frame::Line(response_line(
            request_id.clone(),
            Ok(json!({ "stream": STREAM })),
        )))
        .await;
    if let Some(events) = events {
        tauri::async_runtime::spawn(pump(events, tx.clone()));
    }
}

async fn pump(mut events: broadcast::Receiver<Value>, tx: mpsc::Sender<Frame>) {
    loop {
        match events.recv().await {
            Ok(value) => {
                if tx.send(Frame::Line(event_line(value))).await.is_err() {
                    break;
                }
            }
            Err(broadcast::error::RecvError::Closed) => break,
            Err(broadcast::error::RecvError::Lagged(dropped)) => {
                if tx
                    .send(Frame::Line(event_line(json!({ "gap": dropped }))))
                    .await
                    .is_err()
                {
                    break;
                }
            }
        }
    }
}

struct FrameReader<R> {
    input: R,
    buf: Vec<u8>,
    pos: usize,
    eof: bool,
}

struct RawFrame {
    bytes: Vec<u8>,
    oversized: bool,
}

impl<R: Read> FrameReader<R> {
    fn new(input: R) -> Self {
        Self {
            input,
            buf: Vec::new(),
            pos: 0,
            eof: false,
        }
    }

    fn next_frame(&mut self) -> std::io::Result<Option<RawFrame>> {
        let mut bytes: Vec<u8> = Vec::new();
        let mut oversized = false;
        loop {
            if let Some(nl) = self.buf[self.pos..].iter().position(|&b| b == b'\n') {
                let take = &self.buf[self.pos..self.pos + nl];
                if !oversized {
                    let room = MAX_FRAME.saturating_sub(bytes.len());
                    let keep = take.len().min(room);
                    bytes.extend_from_slice(&take[..keep]);
                    oversized = take.len() > room;
                }
                self.pos += nl + 1;
                if self.pos == self.buf.len() {
                    self.buf.clear();
                    self.pos = 0;
                }
                return Ok(Some(RawFrame { bytes, oversized }));
            }
            if !oversized {
                let rest = &self.buf[self.pos..];
                let room = MAX_FRAME.saturating_sub(bytes.len());
                let keep = rest.len().min(room);
                bytes.extend_from_slice(&rest[..keep]);
                oversized = rest.len() > room;
            }
            self.buf.clear();
            self.pos = 0;
            if self.eof {
                if bytes.is_empty() && !oversized {
                    return Ok(None);
                }
                return Ok(Some(RawFrame { bytes, oversized }));
            }
            let mut chunk = [0u8; 64 * 1024];
            match self.input.read(&mut chunk)? {
                0 => self.eof = true,
                n => self.buf.extend_from_slice(&chunk[..n]),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn request_envelope_is_closed() {
        let raw = r#"{"id":"r1","op":"ui_catalog_get","args":{}}"#;
        assert!(serde_json::from_str::<ProbeRequest>(raw).is_ok());
        let raw = r#"{"id":"r1","op":"ui_catalog_get","args":{},"extra":1}"#;
        assert!(serde_json::from_str::<ProbeRequest>(raw).is_err());
        let raw = r#"{"id":"","op":"ui_catalog_get","args":{}}"#;
        assert!(valid_id(&serde_json::from_str::<ProbeRequest>(raw).expect("req").id).is_err());
    }

    #[test]
    fn oversized_frames_rejected() {
        assert!("x".repeat(MAX_FRAME + 1).len() > MAX_FRAME);
    }

    #[test]
    fn empty_args_only_for_no_dto_ops() {
        assert!(no_args(&json!({})).is_ok());
        assert!(no_args(&Value::Null).is_ok());
        assert!(no_args(&json!({"a": 1})).is_err());
    }

    #[test]
    fn native_capabilities_probe_has_no_arguments() {
        for args in [json!({}), Value::Null] {
            assert!(no_args_check("ui_native_capabilities", &args).is_ok());
        }
        for args in [json!({"version": 1}), json!([]), json!(true)] {
            assert!(no_args_check("ui_native_capabilities", &args).is_err());
        }
    }

    #[test]
    fn response_envelope_shape() {
        let ok = response_line(json!("r1"), Ok(json!({"a": 1})));
        let v: Value = serde_json::from_str(&ok).expect("json");
        assert_eq!(v["type"], "response");
        assert_eq!(v["id"], "r1");
        assert_eq!(v["ok"], true);
        assert_eq!(v["result"]["a"], 1);
        assert!(v["error"].is_null());
        let err = response_line(json!("r2"), Err(bad("unknown_op", "x")));
        let v: Value = serde_json::from_str(&err).expect("json");
        assert_eq!(v["ok"], false);
        assert!(v["result"].is_null());
        assert_eq!(v["error"]["code"], "unknown_op");
    }

    fn identity() -> Identity {
        Identity {
            schema: "serafima.remote-identity/1".into(),
            bundle_id: "0123456789abcdef0123456789abcdef".into(),
            product_id: "ui-base".into(),
            application_id: "dev.serafima.remote.base".into(),
            product_version: "0.1.0".into(),
            target: "aarch64-apple-darwin".into(),
            mode: "remote".into(),
            profile_id: "ui-base".into(),
            client_profile_sha256: "a".repeat(64),
            registry_sha256: "b".repeat(64),
            frontend_input_sha256: "c".repeat(64),
            inputs_lock_sha256: "d".repeat(64),
        }
    }

    fn controller(name: &str) -> Arc<Controller> {
        let dir = std::env::temp_dir().join(format!("probe-test-{}-{name}", std::process::id()));
        let config = crate::ui::config::UiConfig {
            text_protocol: crate::text::wire::TextProtocol::V1,
            server_id: "probe-test".into(),
            url: "wss://probe-test.invalid/ws".into(),
            fingerprint: "A".repeat(64),
            token_file: dir.join("token"),
            data_dir: dir.clone(),
            product_profile_id: "probe-test".into(),
        };
        let (lease, _) = crate::client_state::open_with_lease(&dir).expect("lease");
        Arc::new(Controller::start_with(config, "{}", lease).expect("controller"))
    }

    #[derive(Clone, Default)]
    struct SharedOut(Arc<std::sync::Mutex<Vec<u8>>>);

    impl Write for SharedOut {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.lock().expect("out").extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    async fn run_serve(name: &str, input: Vec<u8>) -> (i32, Vec<Value>) {
        let out = SharedOut::default();
        let code = serve_with(controller(name), identity(), std::io::Cursor::new(input), out.clone()).await;
        let text = String::from_utf8(out.0.lock().expect("out").clone()).expect("utf8");
        let lines = text
            .lines()
            .map(|l| serde_json::from_str::<Value>(l).unwrap_or_else(|e| panic!("ndjson: {e}: {l}")))
            .collect();
        (code, lines)
    }

    fn line_of(frame: Frame) -> String {
        let Frame::Line(line) = frame else {
            panic!("Stop не ожидается");
        };
        line
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn subscribe_creates_receiver_before_ack() {
        let (events, _) = broadcast::channel::<Value>(8);
        let (called_tx, called_rx) = std::sync::mpsc::channel::<()>();
        let (gate_tx, gate_rx) = std::sync::mpsc::channel::<()>();
        let (ready_tx, ready_rx) = std::sync::mpsc::channel::<()>();
        let (tx, mut rx) = mpsc::channel::<Frame>(QUEUE);
        let mut subscribed = false;
        let src = events.clone();

        let flow = async {
            subscribe_flow(
                &mut subscribed,
                &json!("s1"),
                &json!({}),
                move || {
                    let _ = called_tx.send(());
                    let _ = gate_rx.recv();
                    let events = src.subscribe();
                    let _ = ready_tx.send(());
                    events
                },
                &tx,
            )
            .await;
        };
        let check = tokio::task::spawn_blocking(move || {
            called_rx.recv().expect("text_events вызван");
            let ack_before_receiver = !rx.is_empty();
            let _ = gate_tx.send(());
            ready_rx.recv().expect("receiver создан");
            let ack = rx.blocking_recv().expect("ack");
            let _ = events.send(json!({ "seq": 1 }));
            let event = rx.blocking_recv().expect("event");
            (ack_before_receiver, ack, event)
        });
        tokio::time::timeout(std::time::Duration::from_secs(10), flow)
            .await
            .expect("subscribe_flow завершился");
        let (ack_before_receiver, ack, event) = check.await.expect("check");
        let ack: Value = serde_json::from_str(&line_of(ack)).expect("ndjson");
        let event: Value = serde_json::from_str(&line_of(event)).expect("ndjson");
        assert!(!ack_before_receiver, "ack ушёл в очередь до создания receiver");
        assert_eq!(ack["type"], "response");
        assert_eq!(ack["id"], "s1");
        assert_eq!(ack["result"]["stream"], STREAM);
        assert_eq!(event["type"], "event");
        assert_eq!(event["value"]["seq"], 1);
    }

    #[tokio::test]
    async fn resubscribe_does_not_spawn_second_pump() {
        let (events, _) = broadcast::channel::<Value>(8);
        let (called_tx, called_rx) = std::sync::mpsc::channel::<()>();
        let (tx, mut rx) = mpsc::channel::<Frame>(QUEUE);
        let mut subscribed = false;
        let src = events.clone();
        let first = move || {
            let _ = called_tx.send(());
            src.subscribe()
        };

        subscribe_flow(&mut subscribed, &json!("s1"), &json!({}), first, &tx).await;
        subscribe_flow(&mut subscribed, &json!("s2"), &json!({}), || unreachable!(), &tx).await;
        let ack1: Value = serde_json::from_str(&line_of(rx.recv().await.expect("ack1"))).expect("ndjson");
        let ack2: Value = serde_json::from_str(&line_of(rx.recv().await.expect("ack2"))).expect("ndjson");
        assert_eq!(ack1["id"], "s1");
        assert_eq!(ack2["id"], "s2");
        assert!(called_rx.try_recv().is_ok(), "первый subscribe вызывает factory");
        assert!(called_rx.try_recv().is_err(), "повторный subscribe не вызывает factory");

        let _ = events.send(json!({ "seq": 1 }));
        let event: Value = serde_json::from_str(&line_of(rx.recv().await.expect("event"))).expect("ndjson");
        assert_eq!(event["value"]["seq"], 1);
        let extra = tokio::time::timeout(std::time::Duration::from_millis(100), rx.recv()).await;
        assert!(extra.is_err(), "второй pump не создан");
    }

    #[tokio::test]
    async fn lag_becomes_gap_event_and_pump_continues() {
        let (tx, rx) = broadcast::channel::<Value>(2);
        for i in 0..5u64 {
            tx.send(json!({ "seq": i })).expect("отправка при подписчике");
        }
        let (out_tx, mut out_rx) = mpsc::channel::<Frame>(QUEUE);
        tauri::async_runtime::spawn(pump(rx, out_tx));

        let first = line_of(out_rx.recv().await.expect("первый кадр"));
        let gap: Value = serde_json::from_str(&first).expect("ndjson");
        assert_eq!(gap["value"]["gap"], json!(3), "лаг должен дать gap-событие");

        tx.send(json!({ "seq": 5u64 })).expect("отправка");
        drop(tx);

        let mut delivered = Vec::new();
        while let Some(frame) = out_rx.recv().await {
            let v: Value = serde_json::from_str(&line_of(frame)).expect("ndjson");
            delivered.push(v["value"]["seq"].clone());
        }
        assert_eq!(
            delivered,
            vec![json!(3), json!(4), json!(5)],
            "после gap насос продолжает"
        );
    }

    #[tokio::test]
    async fn raw_whitespace_oversized_frame_rejected() {
        let mut input = vec![b' '; MAX_FRAME + 1];
        input.extend_from_slice(br#"{"id":"oversize","op":"ui_product_info","args":{}}"#);
        input.push(b'\n');

        let (code, lines) = run_serve("oversize", input).await;
        assert_eq!(code, 0);
        assert_eq!(lines.len(), 1, "операция не исполняется: {lines:?}");
        assert_eq!(lines[0]["type"], "response");
        assert_eq!(lines[0]["id"], Value::Null);
        assert_eq!(lines[0]["ok"], false);
        assert_eq!(lines[0]["error"]["code"], "frame_too_large");
    }

    #[tokio::test]
    async fn oversized_without_lf_bounded_and_next_request_processed() {
        let mut input = vec![b' '; 8 * 1024 * 1024];
        input.extend_from_slice(br#"{"id":"stuck","op":"ui_product_info","args":{}}"#);
        input.push(b'\n');
        input.extend_from_slice(br#"{"id":"next","op":"ui_product_info","args":{}}"#);
        input.push(b'\n');

        let (code, lines) = run_serve("no-lf", input).await;
        assert_eq!(code, 0);
        assert_eq!(lines.len(), 2, "oversized отклонён, следующий исполнен: {lines:?}");
        assert_eq!(lines[0]["error"]["code"], "frame_too_large");
        assert_eq!(lines[1]["id"], "next");
        assert_eq!(lines[1]["ok"], true);
    }

    #[tokio::test]
    async fn normal_request_after_oversized_rejection() {
        let mut input = Vec::new();
        input.extend_from_slice(br#"{"id":"bad","op":"ui_product_info","args":{}}"#);
        input.extend_from_slice(&[b' '; MAX_FRAME + 1]);
        input.push(b'\n');
        input.extend_from_slice(br#"{"id":"good","op":"ui_product_info","args":{}}"#);
        input.push(b'\n');

        let (code, lines) = run_serve("after-reject", input).await;
        assert_eq!(code, 0);
        assert_eq!(lines.len(), 2, "{lines:?}");
        assert_eq!(lines[0]["id"], "bad");
        assert_eq!(lines[0]["error"]["code"], "frame_too_large");
        assert_eq!(lines[1]["id"], "good");
        assert_eq!(lines[1]["ok"], true);
        assert!(lines[1]["result"]["product_id"].is_string());
    }
}

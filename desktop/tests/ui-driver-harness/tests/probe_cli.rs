use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};

use serde_json::{Value, json};

use serafima_ui_driver_harness::fake_gateway::CommandBehavior;
use serafima_ui_driver_harness::test_support::Stand;

struct ProbeProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl ProbeProcess {
    fn spawn(config_path: &std::path::Path) -> ProbeProcess {
        let bin = target_example_bin("ui_bridge_probe");
        let mut child = Command::new(&bin)
            .arg(config_path)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap_or_else(|e| panic!("spawn {}: {e}", bin.display()));
        let stdin = child.stdin.take().unwrap();
        let stdout = child.stdout.take().unwrap();
        ProbeProcess {
            child,
            stdin,
            stdout: BufReader::new(stdout),
        }
    }

    fn request(&mut self, id: &str, method: &str, input: Value) -> Value {
        let line = serde_json::json!({"type": "request", "id": id, "method": method, "input": input});
        writeln!(self.stdin, "{line}").expect("write request");
        self.stdin.flush().expect("flush request");
        self.next_line()
    }

    fn next_line(&mut self) -> Value {
        let mut line = String::new();
        self.stdout.read_line(&mut line).expect("read probe line");
        serde_json::from_str(line.trim()).expect("probe line json")
    }
}

impl Drop for ProbeProcess {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn target_example_bin(name: &str) -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_TARGET_TMPDIR")).parent().expect("target root")
        .join("debug/examples").join(name)
}

fn build_example() {
    let out = Command::new("cargo")
        .args(["build", "--example", "ui_bridge_probe"])
        .env("CARGO_INCREMENTAL", "0")
        .output()
        .expect("cargo build example");
    assert!(
        out.status.success(),
        "cargo build failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
}

#[test]
fn probe_process_roundtrip() {
    build_example();
    let stand = Stand::spawn("probe-cli");
    let mut probe = ProbeProcess::spawn(&stand.gateway.config_path);

    let attach = probe.request("a1", "bridge.attach", json!({"stream": "catalog", "window": "w1"}));
    assert_eq!(attach["type"], "response");
    assert_eq!(attach["id"], "a1");
    assert_eq!(attach["ok"], true);
    assert_eq!(attach["result"]["cursor"], 0);
    assert_eq!(attach["result"]["snapshot"]["catalog_revision"], "r1");
    assert_eq!(attach["result"]["revision"], "r1");

    let catalog = probe.request("c1", "catalog.get", json!({}));
    assert_eq!(catalog["ok"], true);
    assert_eq!(catalog["result"]["catalog_revision"], "r1");
    assert_eq!(
        catalog["result"]["instance_ids"],
        json!(["formatter_a", "formatter_b", "ui_fixtures"])
    );

    let ctx = json!({
        "owner": {"source": "backend", "server_id": "gateway-test", "instance_id": "formatter_a"},
        "binding": {"endpoint": "primary", "instance_id": "formatter_a"},
        "catalog_token": "r1",
    });
    let command = probe.request(
        "m1",
        "catalog.command",
        json!({"ctx": ctx, "command_id": "set_case", "input": {"case_text": "привет"}, "expected_resource_revision": "s1"}),
    );
    assert_eq!(command["ok"], true, "command: {command}");
    assert_eq!(command["result"]["status"], "known");
    assert_eq!(command["result"]["receipt"]["resource_revision"], "s2");

    let event = probe.next_line();
    assert_eq!(event["type"], "event");
    assert_eq!(event["stream"], "catalog");
    assert_eq!(event["seq"], 1);
    assert_eq!(event["payload"]["status"], "known");

    let drain = probe.request(
        "e1",
        "bridge.events",
        json!({"stream": "catalog", "cursor": 1, "limit": 10}),
    );
    assert_eq!(drain["ok"], true);
    assert_eq!(drain["result"]["events"], json!([]));
    assert_eq!(drain["result"]["cursor"], 1);

    let unknown = probe.request("u1", "catalog.transact", json!({}));
    assert_eq!(unknown["ok"], false);
    assert_eq!(unknown["error"]["code"], "unknown_method");

    writeln!(probe.stdin, "не JSON").expect("write junk");
    probe.stdin.flush().expect("flush junk");
    let recover = probe.request("u2", "catalog.get", json!({}));
    assert_eq!(recover["ok"], true, "probe жив после мусорной строки");

    let bad = probe.request("u3", "catalog.query", json!({"query_id": 3}));
    assert_eq!(bad["ok"], false);
    assert_eq!(bad["error"]["code"], "bad_request");

    let refresh = probe.request("c2", "catalog.get", json!({}));
    assert_eq!(refresh["result"]["catalog_revision"], "r2");
    stand.gateway.set_command_behavior(CommandBehavior::WrongReceipt);
    let blocked = probe.request(
        "m2",
        "catalog.command",
        json!({"ctx": {"owner": ctx["owner"], "binding": ctx["binding"], "catalog_token": "r2"}, "command_id": "set_case", "input": {"case_text": "второй"}, "expected_resource_revision": "s2"}),
    );
    assert_eq!(blocked["result"]["status"], "blocked", "wrong receipt: {blocked}");
    let event = probe.next_line();
    assert_eq!(event["payload"]["status"], "blocked");

    stand.gateway.set_command_behavior(CommandBehavior::ServiceError);
    let refused = probe.request(
        "m3",
        "catalog.command",
        json!({"ctx": {"owner": ctx["owner"], "binding": ctx["binding"], "catalog_token": "r2"}, "command_id": "set_case", "input": {"case_text": "третий"}, "expected_resource_revision": "s3"}),
    );
    assert_eq!(refused["result"]["status"], "unknown", "service error: {refused}");
    assert!(
        refused["result"]["error"]
            .as_str()
            .unwrap_or("")
            .starts_with("service_error"),
        "refused: {refused}"
    );
    let event = probe.next_line();
    assert_eq!(event["payload"]["status"], "unknown");
}

#[test]
fn probe_drafts_and_reopen_cursor() {
    build_example();
    let stand = Stand::spawn("probe-drafts");
    let mut probe = ProbeProcess::spawn(&stand.gateway.config_path);
    let ctx = json!({
        "owner": {"source": "client", "instance_id": "formatter_a"},
        "catalog_token": "r1",
    });
    let key =
        json!({"surface": {"kind": "form", "local_id": "case_form"}, "context_contract": "ctx.v1", "scope_key": "s1"});
    let save = probe.request(
        "d1",
        "catalog.draft_save",
        json!({"ctx": ctx, "key": key, "value": {"case_text": "черновик"}, "draft_schema_version": "1"}),
    );
    assert_eq!(save["ok"], true, "draft save: {save}");
    let read = probe.request("d2", "catalog.draft_read", json!({"ctx": ctx, "key": key}));
    assert_eq!(read["ok"], true);
    assert_eq!(read["result"], json!({"case_text": "черновик"}));
}

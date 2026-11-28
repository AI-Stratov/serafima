use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{Mutex, Once, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

const SERVER_ID: &str = "ui-gw-probe";
const BEARER: &str = "probe-bearer-token";

struct HostProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
    stderr_path: std::path::PathBuf,
}

struct RealHost {
    process: Option<HostProcess>,
    dir: std::path::PathBuf,
    data_dir: std::path::PathBuf,
    client_config: std::path::PathBuf,
    port: u16,
}

impl HostProcess {
    fn read_event(&mut self) -> Value {
        let mut line = String::new();
        let read = self.stdout.read_line(&mut line).expect("read host line");
        if read == 0 {
            let status = self.child.try_wait().ok().flatten();
            let stderr = std::fs::read_to_string(&self.stderr_path).unwrap_or_default();
            panic!("host stdout закрыт, exit={status:?}, stderr: {stderr}");
        }
        serde_json::from_str(line.trim()).expect("host line json")
    }

    fn control(&mut self, payload: Value) -> Value {
        writeln!(self.stdin, "{payload}").expect("write host control");
        self.stdin.flush().expect("flush host control");
        self.read_event()
    }

    fn send(&mut self, payload: Value) {
        writeln!(self.stdin, "{payload}").expect("write host control");
        self.stdin.flush().expect("flush host control");
    }

    fn wait_exit(&mut self, timeout: Duration) -> Option<std::process::ExitStatus> {
        let deadline = Instant::now() + timeout;
        loop {
            match self.child.try_wait().expect("try_wait host") {
                Some(status) => return Some(status),
                None if Instant::now() >= deadline => return None,
                None => std::thread::sleep(Duration::from_millis(100)),
            }
        }
    }
}

impl Drop for HostProcess {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn repo_root() -> std::path::PathBuf {
    std::env::current_dir()
        .expect("cwd")
        .join("../../..")
        .canonicalize()
        .expect("repo root")
}

fn probe_python() -> &'static std::path::PathBuf {
    static VENV: OnceLock<std::path::PathBuf> = OnceLock::new();
    VENV.get_or_init(|| {
        let wheelhouse = std::path::PathBuf::from(
            std::env::var("FORMATTER_PROBE_WHEELHOUSE").expect("FORMATTER_PROBE_WHEELHOUSE required"),
        )
        .canonicalize()
        .expect("wheelhouse");
        let python = std::env::var("FORMATTER_PROBE_PYTHON").unwrap_or_else(|_| "python3.13".into());
        let venv = std::env::current_dir()
            .expect("cwd")
            .join("target/tmp/formatter-probe-venv");
        let bin = venv.join("bin/python");
        let ready = bin.exists()
            && Command::new(&bin)
                .args([
                    "-c",
                    "import serafima_example_formatter, serafima_ui_catalog, serafima_client_gateway, dependency_injector, pydantic_settings",
                ])
                .output()
                .map(|out| out.status.success())
                .unwrap_or(false);
        if !ready {
            static BUILD: Once = Once::new();
            static BUILD_LOCK: Mutex<()> = Mutex::new(());
            let _guard = BUILD_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            BUILD.call_once(|| {
                std::fs::remove_dir_all(&venv).ok();
                std::fs::create_dir_all(venv.parent().expect("target/tmp")).expect("mkdir target/tmp");
                let out = Command::new(&python)
                    .args(["-m", "venv"])
                    .arg(&venv)
                    .output()
                    .expect("venv create");
                assert!(out.status.success(), "venv: {}", String::from_utf8_lossy(&out.stderr));
                let out = Command::new(&bin)
                    .args(["-m", "pip", "install", "--quiet", "--no-index", "--find-links"])
                    .arg(&wheelhouse)
                    .args([
                        "serafima-plugin-sdk",
                        "serafima-plugin-api",
                        "serafima-example-formatter",
                        "serafima-ui-catalog",
                        "serafima-client-gateway",
                        "serafima-example-ui-fixtures",
                        "fastapi",
                        "uvicorn",
                        "prometheus_fastapi_instrumentator",
                        "sentry_sdk",
                        "dependency_injector",
                        "pydantic_settings",
                    ])
                    .output()
                    .expect("pip install wheels");
                assert!(out.status.success(), "pip: {}", String::from_utf8_lossy(&out.stderr));
            });
        }
        bin
    })
}

impl RealHost {
    fn start(tag: &str, clear_trap: bool, port: u16) -> RealHost {
        Self::start_in(tag, clear_trap, port, None)
    }

    fn restart_on(&self, clear_trap: bool, port: u16) -> RealHost {
        Self::start_in("restart", clear_trap, port, Some(&self.dir))
    }

    fn start_in(tag: &str, clear_trap: bool, port: u16, base: Option<&std::path::Path>) -> RealHost {
        let dir = match base {
            Some(base) => base.to_path_buf(),
            None => std::env::temp_dir().join(format!(
                "formatter-probe-{tag}-{}",
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            )),
        };
        std::fs::create_dir_all(dir.join("data")).expect("host dir");
        let data_dir = dir.join("data");
        let certified = rcgen::generate_simple_self_signed(vec!["127.0.0.1".to_string()]).expect("self-signed cert");
        let fingerprint = serafima_protocol::pin::fingerprint(certified.cert.der().as_ref());
        std::fs::write(dir.join("cert.pem"), certified.cert.pem()).expect("write cert");
        std::fs::write(dir.join("key.pem"), certified.signing_key.serialize_pem()).expect("write key");
        std::fs::write(dir.join("token.txt"), BEARER).expect("write token");

        let mut command = Command::new(probe_python());
        command
            .arg(std::env::current_dir().expect("cwd").join("scripts/formatter_host.py"))
            .arg("--backend")
            .arg(repo_root().join("platform/host/src/backend"))
            .arg("--profile")
            .arg(repo_root().join("product/ui-base/profile.toml"))
            .arg("--data-dir")
            .arg(&data_dir)
            .arg("--port")
            .arg(port.to_string());
        if clear_trap {
            command.arg("--clear-trap");
        }
        command
            .env("SERAFIMA_UI_SERVER_ID", SERVER_ID)
            .env("SERAFIMA_UI_BEARER", BEARER)
            .env("SERAFIMA_UI_CERT", dir.join("cert.pem"))
            .env("SERAFIMA_UI_KEY", dir.join("key.pem"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::from(
                std::fs::File::create(dir.join("host.stderr")).expect("host stderr file"),
            ));
        let mut child = command.spawn().expect("spawn formatter_host");
        let mut process = HostProcess {
            stdin: child.stdin.take().expect("host stdin"),
            stdout: BufReader::new(child.stdout.take().expect("host stdout")),
            stderr_path: dir.join("host.stderr"),
            child,
        };
        let ready = process.read_event();
        assert_eq!(ready["event"], "ready", "host ready: {ready}");
        let port = ready["port"].as_u64().expect("host port") as u16;
        let client_config = dir.join("ui-config.json");
        std::fs::write(
            &client_config,
            json!({
                "server_id": SERVER_ID,
                "url": format!("wss://127.0.0.1:{port}/ui/v1/ws"),
                "fingerprint": fingerprint,
                "token_file": dir.join("token.txt"),
                "data_dir": data_dir,
                "product_profile_id": "product-profile",
            })
            .to_string(),
        )
        .expect("write client config");
        RealHost {
            process: Some(process),
            dir,
            data_dir,
            client_config,
            port,
        }
    }

    fn control(&mut self, payload: Value) -> Value {
        self.process.as_mut().expect("host жив").control(payload)
    }

    fn send(&mut self, payload: Value) {
        self.process.as_mut().expect("host жив").send(payload)
    }

    fn state(&mut self) -> Value {
        self.control(json!({"op": "state"}))
    }

    fn wait_exit(&mut self, timeout: Duration) -> Option<std::process::ExitStatus> {
        self.process.as_mut().expect("host жив").wait_exit(timeout)
    }
}

impl Drop for RealHost {
    fn drop(&mut self) {
        self.process = None;
    }
}

struct ProbeProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

impl ProbeProcess {
    fn spawn(config_path: &std::path::Path) -> ProbeProcess {
        let bin = std::path::Path::new(env!("CARGO_TARGET_TMPDIR")).parent().expect("target root")
            .join("debug/examples/ui_bridge_probe");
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
        assert!(!line.is_empty(), "probe stdout закрыт");
        serde_json::from_str(line.trim()).expect("probe line json")
    }
}

impl Drop for ProbeProcess {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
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

fn ctx_for(token: &str) -> Value {
    json!({
        "owner": {"source": "backend", "server_id": SERVER_ID, "instance_id": "formatter_a"},
        "binding": {"endpoint": "primary", "instance_id": "formatter_a"},
        "catalog_token": token,
    })
}

fn command_request(token: &str, case: &str, revision: &str) -> Value {
    json!({
        "ctx": ctx_for(token),
        "command_id": "set_case",
        "input": {"case": case},
        "expected_resource_revision": revision,
    })
}

fn formatter_state(state: &Value) -> &Value {
    assert!(state["formatter"].is_object(), "formatter state: {state}");
    &state["formatter"]
}

fn history_requests(state: &Value) -> Vec<&str> {
    state["formatter"]["history"]
        .as_array()
        .expect("history rows")
        .iter()
        .map(|row| row["request_id"].as_str().expect("history request_id"))
        .collect()
}

#[test]
fn committed_formatter_set_case_service_error_stays_unknown() {
    build_example();
    let mut host = RealHost::start("fault", false, 0);
    let mut probe = ProbeProcess::spawn(&host.client_config);
    let catalog = probe.request("c1", "catalog.get", json!({}));
    assert_eq!(catalog["ok"], true, "catalog: {catalog}");
    let token = catalog["result"]["catalog_revision"].as_str().unwrap().to_string();

    host.control(json!({"op": "plant_trigger"}));
    let faulted = probe.request("m1", "catalog.command", command_request(&token, "upper", "s1"));
    assert_eq!(faulted["ok"], true, "faulted: {faulted}");
    assert_eq!(
        faulted["result"]["status"], "unknown",
        "писатель подтвердил commit, ответ потерян: {faulted}"
    );
    assert!(
        faulted["result"]["error"]
            .as_str()
            .unwrap_or("")
            .contains("не удалось записать вызов в trace"),
        "faulted: {faulted}"
    );
    let state = host.state();
    assert_eq!(
        formatter_state(&state)["settings"][0]["revision"],
        "s2",
        "formatter подтверждает commit: {state}"
    );
    assert_eq!(history_requests(&state).len(), 1);
    let receipt = state["formatter"]["receipts"][0]["receipt"].clone();
    assert_eq!(receipt["resource_revision"], "s2");

    let interrupted: Vec<&str> = state["trace_calls"]
        .as_array()
        .expect("trace calls")
        .iter()
        .filter(|call| call["contract"] == "example.formatter.settings.set_case.v0")
        .map(|call| call["state"].as_str().expect("call state"))
        .collect();
    assert!(
        interrupted.iter().all(|state| *state == "running"),
        "писатель не должен быть завершён в trace: {interrupted:?}"
    );

    let fatal = host.state()["fatal"].as_str().unwrap_or("").to_string();
    assert!(fatal.contains("probe trap"), "fatal_cause обязан назвать шов: {fatal}");
    host.send(json!({"op": "stop"}));
    assert!(
        host.wait_exit(Duration::from_secs(20)).is_some(),
        "host должен завершиться после stop"
    );
    drop(probe);
}

#[test]
fn formatter_reopen_lookup_returns_exact_receipt() {
    build_example();
    let mut host = RealHost::start("reopen", false, 0);
    let mut probe = ProbeProcess::spawn(&host.client_config);
    let catalog = probe.request("c1", "catalog.get", json!({}));
    let token = catalog["result"]["catalog_revision"].as_str().unwrap().to_string();

    host.control(json!({"op": "plant_trigger"}));
    let faulted = probe.request("m1", "catalog.command", command_request(&token, "upper", "s1"));
    assert_eq!(faulted["result"]["status"], "unknown", "faulted: {faulted}");
    let operation_id = faulted["result"]["operation_id"].as_str().unwrap().to_string();
    let state = host.state();
    let stored_receipt = state["formatter"]["receipts"][0]["receipt"].clone();
    let request_id = stored_receipt["request_id"].as_str().unwrap().to_string();
    host.send(json!({"op": "stop"}));
    assert!(host.wait_exit(Duration::from_secs(20)).is_some());
    drop(probe);

    let mut host2 = host.restart_on(true, host.port);
    assert_eq!(host2.port, host.port, "рестарт обязан слушать прежний порт");
    let mut probe2 = ProbeProcess::spawn(&host2.client_config);
    let catalog2 = probe2.request("c2", "catalog.get", json!({}));
    assert_eq!(catalog2["ok"], true, "catalog2: {catalog2}");
    let token2 = catalog2["result"]["catalog_revision"].as_str().unwrap().to_string();
    assert_ne!(token2, token, "новый epoch обязан дать новую ревизию каталога");

    let recovered = probe2.request(
        "m2",
        "catalog.command_recover",
        json!({"ctx": ctx_for(&token2), "operation_id": operation_id}),
    );
    assert_eq!(recovered["ok"], true, "recovered: {recovered}");
    assert_eq!(recovered["result"]["status"], "known", "recovery: {recovered}");
    assert_eq!(
        recovered["result"]["receipt"], stored_receipt,
        "reopen возвращает ровно тот receipt, что записал писатель"
    );
    assert_eq!(recovered["result"]["receipt"]["request_id"], request_id);

    let state2 = host2.state();
    assert_eq!(history_requests(&state2), [request_id.as_str()]);
    assert_eq!(formatter_state(&state2)["settings"][0]["revision"], "s2");
    host2.send(json!({"op": "stop"}));
}

#[test]
fn formatter_writer_count_is_one_without_resend() {
    build_example();
    let mut host = RealHost::start("count", false, 0);
    let mut probe = ProbeProcess::spawn(&host.client_config);
    let catalog = probe.request("c1", "catalog.get", json!({}));
    let token = catalog["result"]["catalog_revision"].as_str().unwrap().to_string();

    host.control(json!({"op": "plant_trigger"}));
    let faulted = probe.request("m1", "catalog.command", command_request(&token, "upper", "s1"));
    assert_eq!(faulted["result"]["status"], "unknown");
    let state = host.state();
    let request_id = state["formatter"]["receipts"][0]["receipt"]["request_id"]
        .as_str()
        .unwrap()
        .to_string();
    assert_eq!(
        history_requests(&state),
        [request_id.as_str()],
        "ровно одна запись history"
    );
    assert_eq!(
        state["formatter"]["receipts"].as_array().unwrap().len(),
        1,
        "ровно один receipt"
    );
    let set_case_calls: Vec<&str> = state["trace_calls"]
        .as_array()
        .expect("trace calls")
        .iter()
        .filter(|call| call["contract"] == "example.formatter.settings.set_case.v0")
        .map(|call| call["state"].as_str().expect("state"))
        .collect();
    assert_eq!(
        set_case_calls,
        ["running"],
        "писатель стартовал один раз и не завершился: {set_case_calls:?}"
    );
    host.send(json!({"op": "stop"}));
    assert!(host.wait_exit(Duration::from_secs(20)).is_some());
}

#[test]
fn formatter_reopen_after_never_recorded_fault_stays_without_receipt() {
    build_example();
    let mut host = RealHost::start("conflict", false, 0);
    let mut probe = ProbeProcess::spawn(&host.client_config);
    let catalog = probe.request("c1", "catalog.get", json!({}));
    let token = catalog["result"]["catalog_revision"].as_str().unwrap().to_string();

    host.control(json!({"op": "plant_trigger", "kind": "insert"}));
    let faulted = probe.request("m1", "catalog.command", command_request(&token, "upper", "s1"));
    assert_eq!(
        faulted["result"]["status"], "unknown",
        "не записано - unknown: {faulted}"
    );
    let operation_id = faulted["result"]["operation_id"].as_str().unwrap().to_string();
    let state = host.state();
    assert_eq!(
        state["formatter"]["receipts"].as_array().unwrap().len(),
        0,
        "писатель не invoked"
    );
    assert_eq!(history_requests(&state).len(), 0);
    assert_eq!(formatter_state(&state)["settings"][0]["revision"], "s1");
    host.send(json!({"op": "stop"}));
    assert!(host.wait_exit(Duration::from_secs(20)).is_some());
    drop(probe);

    let mut host2 = host.restart_on(true, host.port);
    let mut probe2 = ProbeProcess::spawn(&host2.client_config);
    let catalog2 = probe2.request("c2", "catalog.get", json!({}));
    assert_eq!(catalog2["ok"], true, "catalog2: {catalog2}");
    let token2 = catalog2["result"]["catalog_revision"].as_str().unwrap().to_string();
    host2.control(json!({"op": "plant_trigger"}));
    let recovered = probe2.request(
        "m2",
        "catalog.command_recover",
        json!({"ctx": ctx_for(&token2), "operation_id": operation_id}),
    );
    assert_eq!(recovered["ok"], true, "recovered: {recovered}");
    assert_eq!(
        recovered["result"]["status"], "unknown",
        "отравленный канал recovery не должен притвориться blocked: {recovered}"
    );
    assert!(
        recovered["result"]["error"]
            .as_str()
            .unwrap_or("")
            .contains("probe trap")
    );
    assert!(
        recovered["result"]["receipt"].is_null(),
        "reopen не должен возвращать receipt: {recovered}"
    );

    host2.control(json!({"op": "drop_trigger"}));
    let recovered2 = probe2.request(
        "m3",
        "catalog.command_recover",
        json!({"ctx": ctx_for(&token2), "operation_id": operation_id}),
    );
    assert_eq!(recovered2["ok"], true, "recovered2: {recovered2}");
    assert_eq!(
        recovered2["result"]["status"], "unknown",
        "не записанная команда остаётся unknown: {recovered2}"
    );
    assert!(
        recovered2["result"]["receipt"].is_null(),
        "recover не должен выдумывать receipt: {recovered2}"
    );
    let status = probe2.request(
        "m4",
        "catalog.command_status",
        json!({"ctx": ctx_for(&token2), "operation_id": operation_id}),
    );
    assert_eq!(status["result"]["status"], "unknown", "статус после reopen: {status}");
    let state2 = host2.state();
    assert_eq!(
        state2["formatter"]["receipts"].as_array().unwrap().len(),
        0,
        "reopen не писал"
    );
    assert_eq!(history_requests(&state2).len(), 0, "reopen не перепроигрывал команду");
    host2.send(json!({"op": "stop"}));
}

#[test]
fn formatter_sqlite_writer_is_single_process() {
    build_example();
    let mut host = RealHost::start("writer", false, 0);
    let mut probe = ProbeProcess::spawn(&host.client_config);
    let catalog = probe.request("c1", "catalog.get", json!({}));
    let token = catalog["result"]["catalog_revision"].as_str().unwrap().to_string();
    let known = probe.request("m1", "catalog.command", command_request(&token, "upper", "s1"));
    assert_eq!(known["result"]["status"], "known", "known: {known}");
    let state = host.state();
    assert_eq!(history_requests(&state).len(), 1);

    let output = Command::new(probe_python())
        .arg(std::env::current_dir().expect("cwd").join("scripts/formatter_host.py"))
        .arg("--backend")
        .arg(repo_root().join("platform/host/src/backend"))
        .arg("--profile")
        .arg(repo_root().join("product/ui-base/profile.toml"))
        .arg("--data-dir")
        .arg(&host.data_dir)
        .arg("--port")
        .arg("0")
        .env("SERAFIMA_UI_SERVER_ID", SERVER_ID)
        .env("SERAFIMA_UI_BEARER", BEARER)
        .env("SERAFIMA_UI_CERT", host.dir.join("cert.pem"))
        .env("SERAFIMA_UI_KEY", host.dir.join("key.pem"))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .output()
        .expect("spawn второй host");
    assert!(
        !output.status.success(),
        "второй процесс обязан упасть на runtime.lock: stdout={}",
        String::from_utf8_lossy(&output.stdout)
    );
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(
        stderr.contains("каталог данных занят другим процессом"),
        "второй процесс: {stderr}"
    );

    let state_after = host.state();
    assert_eq!(
        history_requests(&state_after).len(),
        1,
        "writer count один: {state_after}"
    );
    assert_eq!(formatter_state(&state_after)["settings"][0]["revision"], "s2");
    host.send(json!({"op": "stop"}));
}

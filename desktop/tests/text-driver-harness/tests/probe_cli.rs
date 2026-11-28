use std::fs;
use std::process::Stdio;
use std::time::{SystemTime, UNIX_EPOCH};

use serafima_text_driver_harness::test_support::{Gateway, init_crypto};

fn ensure_example() -> std::path::PathBuf {
    let target = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.target-text-harness");
    let status = std::process::Command::new("cargo")
        .args(["build", "--locked", "--example", "text_native_probe"])
        .env("CARGO_TARGET_DIR", &target)
        .status()
        .expect("cargo build example");
    assert!(status.success(), "сборка example не удалась");
    target.join("debug/examples/text_native_probe")
}

async fn run_example(
    example: &std::path::Path,
    config: &std::path::Path,
    root: &std::path::Path,
    scenario: &str,
    phase: Option<&str>,
) -> i32 {
    let mut cmd = tokio::process::Command::new(example);
    cmd.arg("--config")
        .arg(config)
        .arg("--state-dir")
        .arg(root.join("state").join(scenario))
        .arg("--evidence-dir")
        .arg(root.join("evidence"))
        .arg("--scenario")
        .arg(scenario);
    if let Some(phase) = phase {
        cmd.arg("--phase").arg(phase);
    }
    cmd.env_clear();
    cmd.env("PATH", std::env::var("PATH").unwrap_or_default());
    cmd.env("HOME", std::env::var("HOME").unwrap_or_default());
    cmd.stdout(Stdio::piped()).stderr(Stdio::piped());
    let output = cmd.output().await.expect("spawn probe");
    let label = phase.map(|p| format!(" --phase {p}")).unwrap_or_default();
    println!("probe {scenario}{label}: exit {:?}", output.status.code());
    println!("stdout: {}", String::from_utf8_lossy(&output.stdout).trim());
    if !output.status.success() {
        println!("stderr: {}", String::from_utf8_lossy(&output.stderr).trim());
    }
    output.status.code().unwrap_or(-1)
}

fn done_result(root: &std::path::Path, name: &str) -> Option<String> {
    let mut raw = fs::read_to_string(root.join("evidence").join(format!("{name}.jsonl"))).unwrap_or_default();
    raw.push_str(&fs::read_to_string(root.join("evidence").join(format!("{name}.done.jsonl"))).unwrap_or_default());
    raw.lines().find_map(|line| {
        serde_json::from_str::<serde_json::Value>(line)
            .ok()
            .filter(|value| value["event"] == "probe_done")
            .and_then(|value| value["result"].as_str().map(str::to_string))
    })
}

fn check_done(root: &std::path::Path, name: &str, expected: &str) {
    assert_eq!(done_result(root, name).as_deref(), Some(expected), "{name}.done.jsonl");
}

async fn cli_scenario(name: &str, scenario: &str, phases: &[(&str, Option<&str>)]) {
    init_crypto();
    let root = std::env::temp_dir().join(format!(
        "d3b-probe-cli-{name}-{}-{}",
        std::process::id(),
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
    ));
    fs::create_dir_all(&root).expect("create root");
    let mut gateway = Gateway::spawn(&root.join("gw-state"), &root.join("gw-data"));
    let config = gateway.config.clone();
    let config_path = root.join("config.json");
    fs::write(
        &config_path,
        serde_json::json!({
            "server_id": config.server_id,
            "url": config.url,
            "fingerprint": config.fingerprint,
            "token_file": config.token_file.display().to_string(),
            "data_dir": root.join("state").join("data").display().to_string(),
        })
        .to_string(),
    )
    .expect("write config");
    let example = ensure_example();
    let mut code_ok = false;
    for (expectation, phase) in phases {
        let code = run_example(&example, &config_path, &root, scenario, *phase).await;
        let journal = fs::read_to_string(gateway.journal_path()).unwrap_or_else(|_| "<нет>".into());
        assert_eq!(
            code,
            0,
            "probe {scenario} {phase:?}: exit {code}\ngateway journal:\n{journal}\nstate: {}",
            fs::read_to_string(root.join("state").join(scenario).join("text-outbox.json"))
                .unwrap_or_else(|_| "<нет>".into())
        );
        check_done(&root, scenario, expectation);
        code_ok = true;
    }
    if let Ok(journal) = fs::read_to_string(gateway.journal_path()) {
        println!("journal {}: {}", scenario, journal.trim());
    } else {
        println!("journal {} отсутствует", gateway.journal_path().display());
    }
    gateway.shutdown().await;
    if code_ok {
        let _ = fs::remove_dir_all(&root);
    } else {
        println!("root сохранён: {}", root.display());
    }
}

#[test]
fn cli_basic() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("basic", "basic", &[("pass", None)]));
}

#[test]
fn cli_ack_loss_cut_then_resume() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("ack", "ack-loss", &[("cut", Some("cut")), ("pass", None)]));
}

#[test]
fn cli_resume_cut_then_replay() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario(
            "resume",
            "resume",
            &[("cut", Some("cut")), ("pass", None)],
        ));
}

#[test]
fn cli_storage_fail() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("storage", "storage-fail", &[("pass", None)]));
}

#[test]
fn cli_commit_cut_then_replay() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario(
            "commit-cut",
            "commit-cut",
            &[("cut", Some("cut")), ("pass", None)],
        ));
}

#[test]
fn cli_cancel_lifecycle() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("cancel", "cancel-lifecycle", &[("pass", None)]));
}

#[test]
fn cli_blocked() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("blocked", "blocked", &[("pass", None)]));
}

#[test]
fn cli_read_history() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("history", "read-history", &[("pass", None)]));
}

#[test]
fn cli_lock_probe() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(cli_scenario("lock", "lock-probe", &[("pass", None)]));
}

#[test]
fn cli_rejects_unknown_scenario() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async {
            init_crypto();
            let root = std::env::temp_dir().join(format!("d3b-probe-cli-bad-{}", std::process::id()));
            fs::create_dir_all(&root).expect("create root");
            let gateway = Gateway::spawn(&root.join("gw-state"), &root.join("gw-data"));
            let config = gateway.config.clone();
            let config_path = root.join("config.json");
            fs::write(
                &config_path,
                serde_json::json!({
                    "server_id": config.server_id,
                    "url": config.url,
                    "fingerprint": config.fingerprint,
                    "token_file": config.token_file.display().to_string(),
                    "data_dir": root.join("state").display().to_string(),
                })
                .to_string(),
            )
            .expect("write config");
            let output = tokio::process::Command::new(ensure_example())
                .arg("--config")
                .arg(&config_path)
                .arg("--state-dir")
                .arg(&root)
                .arg("--evidence-dir")
                .arg(&root)
                .arg("--scenario")
                .arg("нет-такого")
                .output()
                .await
                .expect("spawn probe");
            assert_eq!(output.status.code(), Some(2));
            gateway.shutdown().await;
            let _ = fs::remove_dir_all(&root);
        });
}

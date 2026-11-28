use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

use serafima_text_driver_harness::probe::{self, Flow};
use serafima_text_driver_harness::test_support::{Gateway, init_crypto};
use serafima_text_driver_harness::text::config::TextConfig;

struct Rig {
    gateway: Gateway,
    config: TextConfig,
    state_root: std::path::PathBuf,
}

async fn rig(name: &str) -> Rig {
    init_crypto();
    let root = std::env::temp_dir().join(format!(
        "d3b-probe-{name}-{}-{}",
        std::process::id(),
        SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
    ));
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
            "data_dir": root.join("state").join("data").display().to_string(),
        })
        .to_string(),
    )
    .expect("write config");
    let loaded = TextConfig::load(&config_path).expect("config loadable");
    Rig {
        gateway,
        config: loaded,
        state_root: root.join("state"),
    }
}

async fn run_phase(rig: &Rig, scenario: &str, phase: Option<&str>) -> Flow {
    let state_dir = rig.state_root.join(scenario);
    fs::create_dir_all(&state_dir).expect("create state dir");
    probe::run_scenario(
        &rig.config,
        &state_dir,
        &rig.state_root.join("evidence"),
        scenario,
        phase,
    )
    .await
    .expect("scenario pass")
}

#[test]
fn probe_basic() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("basic").await;
            assert!(matches!(run_phase(&rig, "basic", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_ack_loss_cut_then_resume() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("ack").await;
            assert!(matches!(run_phase(&rig, "ack-loss", Some("cut")).await, Flow::Cut));
            assert!(matches!(run_phase(&rig, "ack-loss", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_resume_cut_then_replay() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("resume").await;
            assert!(matches!(run_phase(&rig, "resume", Some("cut")).await, Flow::Cut));
            assert!(matches!(run_phase(&rig, "resume", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_storage_fail_recovers() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("storage-fail").await;
            assert!(matches!(run_phase(&rig, "storage-fail", None).await, Flow::Done));

            let journal = fs::read_to_string(rig.gateway.journal_path()).unwrap_or_default();
            assert_eq!(
                journal.matches("\"type\":\"admission\"").count(),
                1,
                "gateway увидел лишний submit: {journal}"
            );
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_commit_cut_then_replay() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("commit-cut").await;
            assert!(matches!(run_phase(&rig, "commit-cut", Some("cut")).await, Flow::Cut));
            let journal = fs::read_to_string(rig.gateway.journal_path()).unwrap_or_default();
            assert!(
                !journal.contains("\"type\":\"admission\""),
                "cut до отправки дошёл до gateway: {journal}"
            );
            assert!(matches!(run_phase(&rig, "commit-cut", None).await, Flow::Done));
            let journal = fs::read_to_string(rig.gateway.journal_path()).unwrap_or_default();
            assert_eq!(
                journal.matches("\"type\":\"admission\"").count(),
                1,
                "replay отправил не ровно один submit: {journal}"
            );
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_cancel_priority() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("cancel").await;
            assert!(matches!(run_phase(&rig, "cancel-lifecycle", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_blocked() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("blocked").await;
            assert!(matches!(run_phase(&rig, "blocked", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

#[test]
fn probe_read_history() {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap()
        .block_on(async move {
            let rig = rig("history").await;
            assert!(matches!(run_phase(&rig, "read-history", None).await, Flow::Done));
            rig.gateway.shutdown().await;
        });
}

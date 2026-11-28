pub use serafima_ui_driver_harness::ui;

#[path = "../../../src/distribution/doctor.rs"]
mod doctor;

use std::collections::BTreeMap;
use std::fs::{self, File, FileTimes};
use std::os::unix::fs::{MetadataExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime};

use serde_json::{Value, json};

struct Fixture(PathBuf);

impl Fixture {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let root = std::env::temp_dir().join(format!(
            "doctor-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        fs::create_dir(root.join("state")).unwrap();
        fs::set_permissions(root.join("state"), fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(root.join("token"), b"TOKEN-CANARY-DO-NOT-READ\xff").unwrap();
        fs::set_permissions(root.join("token"), fs::Permissions::from_mode(0o600)).unwrap();
        let fixture = Self(root);
        fixture.config(json!({}));
        fixture
    }

    fn config(&self, overrides: Value) {
        let mut config = json!({
            "server_id":"SERVER-CANARY", "url":"wss://URL-CANARY/ws",
            "fingerprint":"aa".repeat(32), "token_file":self.0.join("token"),
            "data_dir":self.0.join("state"), "product_profile_id":"fixture-profile"
        });
        for (key, value) in overrides.as_object().unwrap() {
            config[key] = value.clone();
        }
        fs::write(self.0.join("remote.json"), config.to_string()).unwrap();
        fs::set_permissions(self.0.join("remote.json"), fs::Permissions::from_mode(0o600)).unwrap();
    }

    fn report(&self) -> Value {
        doctor::report(
            json!({"product_id":"fixture","unknown":"IDENTITY-CANARY"}),
            vec![],
            &self.0.join("remote.json"),
            "fixture-profile",
        )
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn snapshot(path: &Path) -> (u64, u64, u32, i64, i64, i64, i64) {
    let meta = fs::symlink_metadata(path).unwrap();
    (
        meta.ino(),
        meta.len(),
        meta.mode(),
        meta.atime(),
        meta.atime_nsec(),
        meta.mtime(),
        meta.mtime_nsec(),
    )
}

fn inventory(root: &Path) -> BTreeMap<PathBuf, (u64, u64, u32, i64, i64)> {
    fn visit(path: &Path, root: &Path, result: &mut BTreeMap<PathBuf, (u64, u64, u32, i64, i64)>) {
        let meta = fs::symlink_metadata(path).unwrap();
        result.insert(
            path.strip_prefix(root).unwrap().to_path_buf(),
            (meta.ino(), meta.len(), meta.mode(), meta.mtime(), meta.mtime_nsec()),
        );
        if meta.is_dir() {
            for entry in fs::read_dir(path).unwrap() {
                visit(&entry.unwrap().path(), root, result);
            }
        }
    }
    let mut result = BTreeMap::new();
    visit(root, root, &mut result);
    result
}

fn has_issue(report: &Value, code: &str) -> bool {
    report["issues"].as_array().unwrap().contains(&json!(code))
}

#[test]
fn report_uses_only_metadata_for_token_and_state_and_never_leaks_values() {
    let fixture = Fixture::new();
    fs::create_dir(fixture.0.join("state/text")).unwrap();
    fs::set_permissions(fixture.0.join("state/text"), fs::Permissions::from_mode(0o700)).unwrap();
    let paths = [
        "token",
        "state/commands.json",
        "state/drafts.json",
        "state/text/text-outbox.json",
        "state/text/known-directory.json",
    ];
    let mut before = Vec::new();
    for relative in paths {
        let path = fixture.0.join(relative);
        if relative != "token" {
            fs::write(&path, b"HISTORY-DRAFT-CANARY\xff").unwrap();
        }
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        File::open(&path)
            .unwrap()
            .set_times(FileTimes::new().set_accessed(SystemTime::UNIX_EPOCH + Duration::from_secs(1234)))
            .unwrap();
        before.push(snapshot(&path));
    }
    assert!(ui::config::UiConfig::load_for_product(&fixture.0.join("remote.json"), "fixture-profile").is_ok());
    let inventory_before = inventory(&fixture.0);
    let report = fixture.report();
    assert_eq!(inventory(&fixture.0), inventory_before);
    assert_eq!(report["schema"], "serafima.support-report/1");
    assert_eq!(report["config"], json!({"status":"valid","profile":"match"}));
    assert_eq!(
        report["token_file"],
        json!({"status":"present","private":true,"contents_checked":false})
    );
    assert_eq!(report["state"]["files"]["commands"], "present");
    assert_eq!(report["issues"], json!([]));
    for (relative, expected) in paths.into_iter().zip(before) {
        assert_eq!(snapshot(&fixture.0.join(relative)), expected);
    }
    let encoded = report.to_string();
    for canary in [
        "TOKEN-CANARY",
        "HISTORY-DRAFT-CANARY",
        "URL-CANARY",
        "SERVER-CANARY",
        "IDENTITY-CANARY",
        fixture.0.to_str().unwrap(),
        "aa".repeat(32).as_str(),
    ] {
        assert!(!encoded.contains(canary), "report exposed a private value");
    }
}

#[test]
fn missing_malformed_wrong_profile_and_oversized_config_have_static_codes() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.0.join("remote.json")).unwrap();
    let report = fixture.report();
    assert_eq!(report["config"]["status"], "missing");
    assert!(has_issue(&report, "config_missing"));
    for raw in ["{RAW-ERROR-CANARY".to_string(), " ".repeat(65537)] {
        fs::write(fixture.0.join("remote.json"), raw).unwrap();
        let report = fixture.report();
        assert_eq!(report["config"]["status"], "invalid");
        assert!(!report.to_string().contains("RAW-ERROR-CANARY"));
        assert_eq!(report["token_file"]["status"], "not_checked");
    }
    fixture.config(json!({"product_profile_id":"PRIVATE-PROFILE-CANARY"}));
    let report = fixture.report();
    assert_eq!(report["config"]["profile"], "mismatch");
    assert!(has_issue(&report, "config_profile_mismatch"));
    assert!(!report.to_string().contains("PRIVATE-PROFILE-CANARY"));
}

#[test]
fn permissions_missing_token_and_empty_token_are_metadata_warnings() {
    let fixture = Fixture::new();
    for name in ["remote.json", "token", "state"] {
        fs::set_permissions(fixture.0.join(name), fs::Permissions::from_mode(0o777)).unwrap();
    }
    let report = fixture.report();
    assert_eq!(report["config"]["status"], "valid");
    for code in ["config_permissions", "token_permissions", "state_permissions"] {
        assert!(has_issue(&report, code));
    }
    fs::remove_file(fixture.0.join("token")).unwrap();
    assert!(has_issue(&fixture.report(), "token_missing"));
    fs::write(fixture.0.join("token"), b"").unwrap();
    assert!(has_issue(&fixture.report(), "token_empty"));
}

#[test]
fn symlinks_and_nonregular_paths_are_reported_without_following_targets() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.0.join("token")).unwrap();
    symlink(fixture.0.join("remote.json"), fixture.0.join("token")).unwrap();
    assert!(has_issue(&fixture.report(), "token_symlink"));
    fs::remove_file(fixture.0.join("token")).unwrap();
    fs::create_dir(fixture.0.join("token")).unwrap();
    assert!(has_issue(&fixture.report(), "token_not_file"));
    symlink(fixture.0.join("remote.json"), fixture.0.join("state/commands.json")).unwrap();
    let report = fixture.report();
    assert!(has_issue(&report, "state_file_symlink"));
    assert_eq!(report["state"]["files"]["commands"], "unsafe");
    fs::rename(fixture.0.join("state"), fixture.0.join("elsewhere")).unwrap();
    symlink(fixture.0.join("elsewhere"), fixture.0.join("state")).unwrap();
    let report = fixture.report();
    assert!(has_issue(&report, "state_symlink"));
    assert_eq!(report["state"]["files"]["commands"], "not_checked");
    fs::rename(fixture.0.join("remote.json"), fixture.0.join("config-target")).unwrap();
    symlink(fixture.0.join("config-target"), fixture.0.join("remote.json")).unwrap();
    assert!(has_issue(&fixture.report(), "config_symlink"));
}

#[test]
fn parent_symlinks_and_invalid_reference_paths_are_static_and_do_not_touch_state() {
    let fixture = Fixture::new();
    symlink(fixture.0.join("state"), fixture.0.join("link")).unwrap();
    fixture.config(json!({"token_file":fixture.0.join("link/secret")}));
    assert!(has_issue(&fixture.report(), "token_path_unsafe"));
    fixture.config(json!({"data_dir":"../PRIVATE-PATH-CANARY"}));
    let report = fixture.report();
    assert!(has_issue(&report, "config_invalid"));
    assert!(!report.to_string().contains("PRIVATE-PATH-CANARY"));
}

#[test]
fn bundle_issues_are_whitelisted_and_counted_without_raw_errors() {
    let fixture = Fixture::new();
    let report = doctor::report(
        Value::Null,
        vec![
            "file_digest_mismatch".into(),
            "RAW-BUNDLE-PATH-CANARY".into(),
            "file_digest_mismatch".into(),
        ],
        &fixture.0.join("remote.json"),
        "fixture-profile",
    );
    assert_eq!(
        report["bundle"],
        json!({"status":"issues","issue_count":3,"issues":["bundle_issue_unknown","file_digest_mismatch"]})
    );
    assert!(!report.to_string().contains("RAW-BUNDLE-PATH-CANARY"));
}

#[test]
fn fifo_token_and_state_files_are_never_opened_for_reading() {
    let fixture = Fixture::new();
    fs::remove_file(fixture.0.join("token")).unwrap();
    for relative in ["token", "state/commands.json"] {
        assert!(
            std::process::Command::new("mkfifo")
                .arg(fixture.0.join(relative))
                .status()
                .unwrap()
                .success()
        );
    }
    let config = fixture.0.join("remote.json");
    let (send, receive) = std::sync::mpsc::channel();
    let worker = std::thread::spawn(move || {
        let report = doctor::report(Value::Null, vec![], &config, "fixture-profile");
        send.send(report).unwrap();
    });
    let report = receive
        .recv_timeout(Duration::from_secs(2))
        .expect("doctor attempted a blocking FIFO read");
    worker.join().unwrap();
    assert!(has_issue(&report, "token_not_file"));
    assert!(has_issue(&report, "state_file_not_file"));
    assert_eq!(report["token_file"]["status"], "unsafe");
    assert_eq!(report["state"]["files"]["commands"], "unsafe");
}

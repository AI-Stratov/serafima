use std::collections::BTreeSet;
use std::fs::{self, Metadata, OpenOptions};
use std::io::Read;
use std::path::{Component, Path, PathBuf};

use serde::Deserialize;
use serde_json::{Value, json};

const BUNDLE_CODES: &[&str] = &[
    "identity_missing",
    "identity_invalid",
    "resources_root_missing",
    "manifest_missing",
    "manifest_invalid",
    "identity_manifest_mismatch",
    "client_profile_digest_mismatch",
    "registry_digest_mismatch",
    "frontend_missing",
    "file_size_mismatch",
    "file_digest_mismatch",
    "license_digest_mismatch",
    "file_missing",
    "resource_escape",
    "file_io",
];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Config {
    server_id: String,
    url: String,
    fingerprint: String,
    token_file: String,
    data_dir: String,
    product_profile_id: String,
    #[serde(default = "default_protocol")]
    text_protocol: String,
}

fn default_protocol() -> String {
    "serafima.text.v1".into()
}

fn normalized(path: &Path) -> bool {
    let Some(raw) = path.to_str() else { return false };
    path.is_absolute()
        && !raw.ends_with('/')
        && !raw.contains("//")
        && !raw.split('/').any(|part| part == "." || part == "..")
}

fn safe_parents(path: &Path) -> bool {
    let mut current = PathBuf::new();
    for component in path.parent().into_iter().flat_map(Path::components) {
        if !matches!(component, Component::RootDir | Component::Normal(_)) {
            return false;
        }
        current.push(component);
        match fs::symlink_metadata(&current) {
            Ok(meta) if meta.is_dir() && !meta.file_type().is_symlink() => (),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return true,
            _ => return false,
        }
    }
    true
}

#[cfg(unix)]
fn private(meta: &Metadata) -> bool {
    use std::os::unix::fs::PermissionsExt;
    meta.permissions().mode() & 0o077 == 0
}

#[cfg(not(unix))]
fn private(_: &Metadata) -> bool {
    false
}

fn issue(issues: &mut BTreeSet<String>, prefix: &str, suffix: &str) {
    issues.insert(format!("{prefix}_{suffix}"));
}

fn unchecked() -> Value {
    json!({"status":"not_checked", "private":null, "contents_checked":false})
}

fn metadata(path: &Path, directory: bool, prefix: &str, missing_issue: bool, issues: &mut BTreeSet<String>) -> Value {
    if !normalized(path) || !safe_parents(path) {
        issue(issues, prefix, "path_unsafe");
        return json!({"status":"unsafe", "private":null, "contents_checked":false});
    }
    match fs::symlink_metadata(path) {
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            if missing_issue {
                issue(issues, prefix, "missing");
            }
            json!({"status":"missing", "private":null, "contents_checked":false})
        }
        Err(_) => {
            issue(issues, prefix, "unreadable");
            json!({"status":"unreadable", "private":null, "contents_checked":false})
        }
        Ok(meta) => {
            let problem = if meta.file_type().is_symlink() {
                Some("symlink")
            } else if directory && !meta.is_dir() {
                Some("not_directory")
            } else if !directory && !meta.is_file() {
                Some("not_file")
            } else {
                None
            };
            if let Some(code) = problem {
                issue(issues, prefix, code);
                return json!({"status":"unsafe", "private":null, "contents_checked":false});
            }
            let private = private(&meta);
            if !private {
                issue(issues, prefix, "permissions");
            }
            if prefix == "token" && meta.len() == 0 {
                issue(issues, prefix, "empty");
            }
            json!({"status":"present", "private":private, "contents_checked":false})
        }
    }
}

fn config(path: &Path, profile_id: &str, issues: &mut BTreeSet<String>) -> (Value, Option<Config>) {
    let meta = metadata(path, false, "config", true, issues);
    let status = match meta["status"].as_str().unwrap() {
        "missing" => "missing",
        "unreadable" => "unreadable",
        "unsafe" => "unsafe",
        _ => "valid",
    };
    let failure = |status: &str| (json!({"status":status,"profile":"unknown"}), None);
    if status != "valid" {
        return failure(status);
    }
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        #[cfg(target_os = "macos")]
        options.custom_flags(0x100);
        #[cfg(target_os = "linux")]
        options.custom_flags(0x20000);
    }
    let Ok(mut source) = options.open(path) else {
        issue(issues, "config", "unreadable");
        return failure("unreadable");
    };
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let stable = fs::symlink_metadata(path)
            .ok()
            .zip(source.metadata().ok())
            .is_some_and(|(current, opened)| {
                current.is_file()
                    && current.dev() == opened.dev()
                    && current.ino() == opened.ino()
                    && safe_parents(path)
            });
        if !stable {
            issue(issues, "config", "path_unsafe");
            return failure("unsafe");
        }
    }
    let mut raw = Vec::new();
    if source.by_ref().take(65537).read_to_end(&mut raw).is_err() {
        issue(issues, "config", "unreadable");
        return failure("unreadable");
    }
    if raw.len() > 65536 {
        issue(issues, "config", "too_large");
        return failure("invalid");
    }
    let Ok(config) = serde_json::from_slice::<Config>(&raw) else {
        issue(issues, "config", "invalid");
        return failure("invalid");
    };
    if config.product_profile_id != profile_id {
        issue(issues, "config", "profile_mismatch");
        return (json!({"status":"invalid","profile":"mismatch"}), None);
    }
    if [
        &config.server_id,
        &config.url,
        &config.fingerprint,
        &config.token_file,
        &config.data_dir,
        &config.product_profile_id,
    ]
    .iter()
    .any(|value| value.trim().is_empty())
        || !config.url.starts_with("wss://")
        || serafima_protocol::pin::client_config(&config.fingerprint).is_err()
        || !normalized(Path::new(&config.token_file))
        || !normalized(Path::new(&config.data_dir))
        || !matches!(config.text_protocol.as_str(), "serafima.text.v1" | "serafima.text.v2")
    {
        issue(issues, "config", "invalid");
        return failure("invalid");
    }
    (json!({"status":"valid","profile":"match"}), Some(config))
}

pub fn report(identity: Value, product_issues: Vec<String>, config_path: &Path, profile_id: &str) -> Value {
    let identity = if identity.is_object() {
        let mut safe = serde_json::Map::new();
        for key in [
            "product_id",
            "application_id",
            "product_version",
            "bundle_id",
            "profile_id",
            "target",
        ] {
            if let Some(value) = identity.get(key).and_then(Value::as_str) {
                safe.insert(key.into(), json!(value));
            }
        }
        Value::Object(safe)
    } else {
        Value::Null
    };
    let bundle_codes: BTreeSet<_> = product_issues
        .iter()
        .map(|code| {
            if BUNDLE_CODES.contains(&code.as_str()) {
                code.as_str()
            } else {
                "bundle_issue_unknown"
            }
        })
        .collect();
    let mut issues = BTreeSet::new();
    let (config_status, config) = config(config_path, profile_id, &mut issues);
    let mut token = unchecked();
    let mut state = unchecked();
    let mut files =
        json!({"commands":"not_checked","drafts":"not_checked","text_outbox":"not_checked","directory":"not_checked"});
    if let Some(config) = config {
        token = metadata(Path::new(&config.token_file), false, "token", true, &mut issues);
        let data = Path::new(&config.data_dir);
        state = metadata(data, true, "state", true, &mut issues);
        if state["status"] == "present" {
            for (key, relative) in [
                ("commands", "commands.json"),
                ("drafts", "drafts.json"),
                ("text_outbox", "text/text-outbox.json"),
                ("directory", "text/known-directory.json"),
            ] {
                files[key] = metadata(&data.join(relative), false, "state_file", false, &mut issues)["status"].clone();
            }
        }
    }
    state["files"] = files;
    json!({
        "schema":"serafima.support-report/1", "identity":identity,
        "bundle":{"status":if product_issues.is_empty() { "ok" } else { "issues" }, "issue_count":product_issues.len(), "issues":bundle_codes},
        "config":config_status, "token_file":token, "state":state, "issues":issues,
    })
}

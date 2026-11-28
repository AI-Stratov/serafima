pub mod config;
pub mod doctor;
pub mod draft_recovery;
pub mod manifest;
pub mod onboarding;
pub mod paths;
pub mod probe;

use std::path::Path;
use std::sync::OnceLock;

use serde_json::{Value, json};

pub use manifest::Identity;

pub fn bootstrap(config_arg: Option<&str>) -> Result<onboarding::Bootstrap, String> {
    let identity = identity()?;
    let root = paths::resources_root().map_err(|_| "Не удалось проверить состав приложения".to_string())?;
    if !verify_at(&root, &identity).is_empty() {
        return Err("Состав приложения повреждён".into());
    }
    let profile = embedded_client_profile().ok_or("Нет профиля приложения")?;
    let policy = onboarding::ConnectionPolicy::parse(
        CONNECTION_POLICY_JSON.ok_or("Нет правил совместимости сервера")?,
        profile,
    )
    .map_err(|error| error.message)?;
    onboarding::Bootstrap::new_with_policy(
        config::config_path(config_arg, &identity)?,
        &identity.profile_id,
        profile,
        &policy,
    )
    .map(|setup| {
        if crate::ui::config::text_mode_selected() {
            setup.blocked("setup_unavailable")
        } else {
            setup
        }
    })
    .map_err(|error| error.message)
}

pub fn support_report(config_arg: Option<&str>) -> Value {
    let parsed = identity().ok();
    let mut issues = Vec::new();
    let identity_value = parsed
        .as_ref()
        .and_then(|identity| serde_json::to_value(identity).ok())
        .unwrap_or(Value::Null);
    if let Some(identity) = parsed.as_ref() {
        match paths::resources_root() {
            Ok(root) => issues.extend(verify_at(&root, identity)),
            Err(_) => issues.push("resources_root_missing".to_string()),
        }
    } else {
        issues.push("identity_invalid".to_string());
    }
    let path = config_arg
        .map(std::path::PathBuf::from)
        .or_else(|| {
            parsed
                .as_ref()
                .and_then(|identity| config::config_path(None, identity).ok())
        })
        .unwrap_or_default();
    let profile_id = parsed
        .as_ref()
        .map(|identity| identity.profile_id.as_str())
        .unwrap_or("");
    doctor::report(identity_value, issues, &path, profile_id)
}

const CHECK_SCHEMA: &str = "serafima.remote-check/1";
const MANIFEST_FILE: &str = "product-manifest.json";

include!(concat!(env!("OUT_DIR"), "/remote_staging.rs"));

pub fn embedded_identity() -> Option<&'static str> {
    IDENTITY_JSON
}

pub fn embedded_client_profile() -> Option<&'static str> {
    CLIENT_PROFILE_JSON
}

pub fn identity() -> Result<Identity, String> {
    static PARSED: OnceLock<Result<Identity, String>> = OnceLock::new();
    PARSED
        .get_or_init(|| {
            embedded_identity()
                .ok_or_else(|| "сборка без embedded product identity".to_string())
                .and_then(Identity::parse)
        })
        .clone()
}

pub fn sha256_file(path: &Path) -> Result<String, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(sha256_hex(&bytes))
}

fn sha256_hex(bytes: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, bytes)
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub fn verify_at(root: &paths::ResourceRoot, identity: &Identity) -> Vec<String> {
    verify_bound(
        root,
        identity,
        DRAFT_POLICY_JSON,
        CONNECTION_POLICY_JSON,
        embedded_client_profile(),
    )
}

fn verify_bound(
    root: &paths::ResourceRoot,
    identity: &Identity,
    policy_json: Option<&str>,
    connection_json: Option<&str>,
    profile: Option<&str>,
) -> Vec<String> {
    let mut failures = Vec::new();

    let manifest_raw = match root.read(MANIFEST_FILE) {
        Ok(bytes) => bytes,
        Err(paths::PathError::Missing(_)) => return vec!["manifest_missing".to_string()],
        Err(e) => return vec![e.failure_id()],
    };
    let manifest = match manifest::ProductManifest::parse(&String::from_utf8_lossy(&manifest_raw)) {
        Ok(manifest) => manifest,
        Err(_) => return vec!["manifest_invalid".to_string()],
    };
    if manifest.identity != *identity {
        return vec!["identity_manifest_mismatch".to_string()];
    }

    for (path, expected, id) in [
        (
            &manifest.client_profile,
            &identity.client_profile_sha256,
            "client_profile",
        ),
        (&manifest.registry, &identity.registry_sha256, "registry"),
    ] {
        match root.read(path) {
            Ok(bytes) if sha256_hex(&bytes) != *expected => failures.push(format!("{id}_digest_mismatch")),
            Ok(_) => {}
            Err(e) => failures.push(e.failure_id()),
        }
    }
    if root.resolve(&manifest.frontend).is_err() {
        failures.push("frontend_missing".to_string());
    }
    if profile.map(|raw| sha256_hex(raw.as_bytes())).as_ref() != Some(&identity.client_profile_sha256) {
        failures.push("embedded_profile_digest_mismatch".into());
    }
    match (root.read(&manifest.draft_policy), policy_json, profile) {
        (Ok(bytes), Some(raw), Some(profile))
            if bytes == raw.as_bytes()
                && crate::ui::draft_policy::Policy::parse(raw, profile).is_ok()
                && crate::ui::draft_policy::version_at_least(
                    &identity.product_version,
                    crate::ui::draft_policy::MIN_NATIVE_VERSION,
                ) => {}
        _ => failures.push("draft_policy_invalid".into()),
    }
    match (root.read(&manifest.connection_policy), connection_json, profile) {
        (Ok(bytes), Some(raw), Some(profile))
            if bytes == raw.as_bytes() && onboarding::ConnectionPolicy::parse(raw, profile).is_ok() => {}
        _ => failures.push("connection_policy_invalid".into()),
    }

    for entry in &manifest.files {
        match root.read(&entry.path) {
            Ok(bytes) => {
                if bytes.len() as u64 != entry.size {
                    failures.push("file_size_mismatch".to_string());
                }
                if sha256_hex(&bytes) != entry.sha256 {
                    failures.push("file_digest_mismatch".to_string());
                }
            }
            Err(e) => failures.push(e.failure_id()),
        }
    }
    for license in &manifest.licenses {
        match root.read(&license.path) {
            Ok(bytes) if sha256_hex(&bytes) != license.sha256 => failures.push("license_digest_mismatch".to_string()),
            Ok(_) => {}
            Err(e) => failures.push(e.failure_id()),
        }
    }
    failures
}

pub fn check_product() -> i32 {
    let (identity_value, parsed, mut failures) = match embedded_identity() {
        None => (Value::Null, None, vec!["identity_missing".to_string()]),
        Some(raw) => match Identity::parse(raw) {
            Ok(identity) => {
                let value = serde_json::to_value(&identity).expect("identity в JSON");
                (value, Some(identity), Vec::new())
            }
            Err(_) => (Value::Null, None, vec!["identity_invalid".to_string()]),
        },
    };
    if let Some(identity) = &parsed {
        match paths::resources_root() {
            Ok(root) => failures.extend(verify_at(&root, identity)),
            Err(_) => failures.push("resources_root_missing".to_string()),
        }
    }
    let status = if failures.is_empty() { "pass" } else { "fail" };
    println!(
        "{}",
        json!({ "schema": CHECK_SCHEMA, "identity": identity_value, "status": status, "failures": failures })
    );
    if status == "pass" { 0 } else { 2 }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    const PROFILE: &str = r#"{"client_instances":[]}"#;

    fn policy_json() -> String {
        json!({"schema":"serafima.draft-policy/1","cohort":"surface-identity.v2","min_native_version":"0.1.1","client_profile_sha256":sha256_hex(PROFILE.as_bytes()),"modules":[],"rules":[],"cross_context":[]}).to_string()
    }

    fn connection_json() -> String {
        json!({"schema":"serafima.remote-connection-policy/1","client_profile_sha256":sha256_hex(PROFILE.as_bytes()),"optional_availability_bindings":[]}).to_string()
    }

    fn verify_fixture(root: &paths::ResourceRoot, identity: &Identity) -> Vec<String> {
        verify_bound(
            root,
            identity,
            Some(&policy_json()),
            Some(&connection_json()),
            Some(PROFILE),
        )
    }

    const IDENTITY_SCHEMA: &str = "serafima.remote-identity/1";

    const CORPUS_CONTEXT: &str = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../product/tests/fixtures/remote-corpus-context.json"
    );

    #[derive(serde::Deserialize)]
    #[serde(deny_unknown_fields)]
    struct CorpusContext {
        schema: String,
        corpus_file: String,
        corpus_sha256: String,
        native_version: String,
    }

    fn corpus_with_context() -> (Value, String) {
        let raw = std::fs::read(CORPUS_CONTEXT).expect("corpus context");
        let value = crate::ui::draft_policy::strict_json(&raw).expect("strict corpus context JSON");
        let context: CorpusContext = serde_json::from_value(value).expect("corpus context fields");
        assert_eq!(context.schema, "serafima.remote-corpus-context/1");
        assert!(crate::ui::draft_policy::version_at_least(
            &context.native_version,
            &context.native_version
        ));
        assert!(matches!(
            std::path::Path::new(&context.corpus_file)
                .components()
                .collect::<Vec<_>>()
                .as_slice(),
            [std::path::Component::Normal(_)]
        ));
        let path = std::path::Path::new(CORPUS_CONTEXT)
            .parent()
            .unwrap()
            .join(&context.corpus_file);
        let bytes = std::fs::read(path).expect("corpus bytes");
        assert_eq!(sha256_hex(&bytes), context.corpus_sha256, "frozen corpus SHA256");
        (
            serde_json::from_slice(&bytes).expect("corpus JSON"),
            context.native_version,
        )
    }

    #[test]
    fn corpus_cases() {
        let (corpus, expected_version) = corpus_with_context();
        let cases = corpus["cases"].as_array().expect("cases");
        assert!(!cases.is_empty());
        for case in cases {
            let name = case["name"].as_str().expect("name").to_string();
            let object = &case["object"];
            let accepted = match case["kind"].as_str().expect("kind") {
                "identity" => Identity::from_corpus(object, &expected_version).is_ok(),
                "manifest" => manifest::ProductManifest::parse_corpus(&object.to_string(), &expected_version).is_ok(),
                "config" => {
                    let path = config_path(&name);
                    std::fs::write(&path, object.to_string()).expect("config");
                    crate::ui::config::UiConfig::load_for_product(
                        &path,
                        object["product_profile_id"].as_str().expect("profile"),
                    )
                    .is_ok()
                }
                other => panic!("неизвестный kind {other}"),
            };
            assert_eq!(accepted, case["expect"] == "accept", "case {name}");
        }
    }

    #[test]
    fn production_native_rejects_historical_corpus_identity() {
        let (corpus, expected_version) = corpus_with_context();
        assert_ne!(expected_version, env!("CARGO_PKG_VERSION"));
        let historical = corpus["cases"]
            .as_array()
            .unwrap()
            .iter()
            .find(|case| case["kind"] == "identity" && case["expect"] == "accept")
            .expect("historical identity acceptance vector");
        assert!(Identity::from_value(&historical["object"]).is_err());
        assert!(Identity::parse(&historical["object"].to_string()).is_err());
        let historical_manifest = corpus["cases"]
            .as_array()
            .unwrap()
            .iter()
            .find(|case| case["kind"] == "manifest" && case["expect"] == "accept")
            .expect("historical manifest acceptance vector");
        assert!(manifest::ProductManifest::parse(&historical_manifest["object"].to_string()).is_err());
    }

    fn config_path(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("distribution-corpus-{}", std::process::id()));
        std::fs::create_dir_all(&dir).expect("mkdir");
        dir.join(format!("{name}.json"))
    }

    fn identity_value(product: &str) -> Value {
        serde_json::json!({
            "schema": IDENTITY_SCHEMA,
            "bundle_id": "0123456789abcdef0123456789abcdef",
            "product_id": product,
            "application_id": if product == "ui-base" { "dev.serafima.remote.base" } else { "dev.serafima.remote.sc" },
            "product_version": env!("CARGO_PKG_VERSION"),
            "target": "aarch64-apple-darwin",
            "mode": "remote",
            "profile_id": product,
            "client_profile_sha256": sha256_hex(PROFILE.as_bytes()),
            "registry_sha256": sha256_hex(b"export{}"),
            "frontend_input_sha256": "c".repeat(64),
            "inputs_lock_sha256": "d".repeat(64),
        })
    }

    fn app_root(dir: &Path) -> paths::ResourceRoot {
        paths::ResourceRoot::open(dir).expect("root")
    }

    fn write_file(path: &Path, bytes: &[u8]) {
        std::fs::create_dir_all(path.parent().expect("parent")).expect("mkdir");
        std::fs::write(path, bytes).expect("write");
    }

    fn prepare_app(dir: &Path, product: &str) -> Identity {
        write_file(&dir.join("draft-policy.json"), policy_json().as_bytes());
        write_file(&dir.join("connection-policy.json"), connection_json().as_bytes());
        let files = [
            ("client.json", PROFILE.as_bytes()),
            ("registry.generated.ts", &b"export{}"[..]),
            ("ui/index.html", &b"<html></html>"[..]),
            ("licenses/LICENSE.txt", &b"MIT"[..]),
        ];
        for (path, bytes) in files {
            write_file(&dir.join(path), bytes);
        }
        let manifest = serde_json::json!({
            "schema": "serafima.remote-product/2",
            "identity": identity_value(product),
            "refs": {
                "client_profile": {"root": "resources", "path": "client.json"},
                "draft_policy": {"root":"resources","path":"draft-policy.json"},
                "connection_policy": {"root":"resources","path":"connection-policy.json"},
                "registry": {"root": "resources", "path": "registry.generated.ts"},
                "frontend": {"root": "resources", "path": "ui/index.html"},
                "python": null, "guardian": null, "bootstrap": null, "host": null, "runtime_artifacts": null
            },
            "files": [
                {"path": "client.json", "sha256": sha256_hex(PROFILE.as_bytes()), "size": PROFILE.len()},
                {"path": "registry.generated.ts", "sha256": sha256_hex(b"export{}"), "size": 8},
                {"path": "ui/index.html", "sha256": sha256_hex(b"<html></html>"), "size": 13}
            ],
            "licenses": [
                {"name": "LICENSE", "path": "licenses/LICENSE.txt", "sha256": sha256_hex(b"MIT")}
            ]
        });
        write_file(
            &dir.join(MANIFEST_FILE),
            serde_json::to_vec(&manifest).expect("json").as_slice(),
        );
        Identity::from_value(&identity_value(product)).expect("identity")
    }

    #[test]
    fn valid_app_passes() {
        let dir = temp_dir();
        let identity = prepare_app(&dir, "ui-base");
        assert_eq!(verify_fixture(&app_root(&dir), &identity), Vec::<String>::new());
    }

    #[test]
    fn private_policies_cannot_bind_a_different_embedded_profile_than_identity() {
        let dir = temp_dir();
        let identity = prepare_app(&dir, "ui-base");
        let other_profile = format!("{PROFILE} ");
        let mut draft: Value = serde_json::from_str(&policy_json()).unwrap();
        draft["client_profile_sha256"] = json!(sha256_hex(other_profile.as_bytes()));
        let mut connection: Value = serde_json::from_str(&connection_json()).unwrap();
        connection["client_profile_sha256"] = draft["client_profile_sha256"].clone();
        let draft = draft.to_string();
        let connection = connection.to_string();
        write_file(&dir.join("draft-policy.json"), draft.as_bytes());
        write_file(&dir.join("connection-policy.json"), connection.as_bytes());
        assert_eq!(
            verify_bound(
                &app_root(&dir),
                &identity,
                Some(&draft),
                Some(&connection),
                Some(&other_profile)
            ),
            vec!["embedded_profile_digest_mismatch"]
        );
    }

    #[test]
    fn missing_manifest_fails() {
        let dir = temp_dir();
        let identity = Identity::from_value(&identity_value("ui-base")).expect("identity");
        assert_eq!(verify_fixture(&app_root(&dir), &identity), vec!["manifest_missing"]);
    }

    #[test]
    fn tampered_file_fails() {
        let dir = temp_dir();
        let identity = prepare_app(&dir, "ui-base");
        write_file(&dir.join("client.json"), b"ab");
        assert_eq!(
            verify_fixture(&app_root(&dir), &identity),
            vec![
                "client_profile_digest_mismatch",
                "file_size_mismatch",
                "file_digest_mismatch"
            ]
        );
    }

    #[test]
    fn escaped_ref_fails() {
        let dir = temp_dir();
        let identity = prepare_app(&dir, "ui-base");

        std::fs::remove_file(dir.join("client.json")).expect("remove");
        std::os::unix::fs::symlink("/etc/hosts", dir.join("client.json")).expect("symlink");
        assert!(verify_fixture(&app_root(&dir), &identity).contains(&"resource_escape".to_string()));
    }

    #[test]
    fn manifest_identity_mismatch_fails() {
        let dir = temp_dir();
        prepare_app(&dir, "ui-base");

        let other = Identity::from_value(&identity_value("ui-text-sc")).expect("identity");
        assert_eq!(
            verify_fixture(&app_root(&dir), &other),
            vec!["identity_manifest_mismatch"]
        );
    }

    #[test]
    fn production_product_keeps_exact_manifest_identity_binding() {
        let dir = temp_dir();
        prepare_app(&dir, "ui-base");
        let mut value = identity_value("assistant");
        value["application_id"] = json!("dev.serafima.next");
        let expected = Identity::from_value(&value).expect("production identity");
        let path = dir.join(MANIFEST_FILE);
        let mut manifest: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        manifest["identity"] = value;
        write_file(&path, &serde_json::to_vec(&manifest).unwrap());
        assert!(verify_fixture(&app_root(&dir), &expected).is_empty());
        for (field, replacement) in [
            ("application_id", json!("org.other.application")),
            ("bundle_id", json!("fedcba9876543210fedcba9876543210")),
            ("frontend_input_sha256", json!("e".repeat(64))),
        ] {
            let mut other = manifest.clone();
            other["identity"][field] = replacement;
            write_file(&path, &serde_json::to_vec(&other).unwrap());
            assert_eq!(
                verify_fixture(&app_root(&dir), &expected),
                vec!["identity_manifest_mismatch"],
                "{field}"
            );
        }
    }

    #[test]
    fn check_product_exit_codes() {
        assert_eq!(check_product(), 2);
    }

    fn temp_dir() -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "distribution-test-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .expect("clock")
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).expect("mkdir");
        dir
    }
}

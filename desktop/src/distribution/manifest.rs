use serde::Deserialize;
use serde_json::Value;

const IDENTITY_SCHEMA: &str = "serafima.remote-identity/1";
pub const MANIFEST_SCHEMA: &str = "serafima.remote-product/2";
const MANIFEST_FILE: &str = "product-manifest.json";
const TARGET: &str = "aarch64-apple-darwin";
const MODE: &str = "remote";
const VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct IdentityFile {
    schema: String,
    bundle_id: String,
    product_id: String,
    application_id: String,
    product_version: String,
    target: String,
    mode: String,
    profile_id: String,
    client_profile_sha256: String,
    registry_sha256: String,
    frontend_input_sha256: String,
    inputs_lock_sha256: String,
}

#[derive(Clone, PartialEq, Eq, serde::Serialize)]
pub struct Identity {
    pub schema: String,
    pub bundle_id: String,
    pub product_id: String,
    pub application_id: String,
    pub product_version: String,
    pub target: String,
    pub mode: String,
    pub profile_id: String,
    pub client_profile_sha256: String,
    pub registry_sha256: String,
    pub frontend_input_sha256: String,
    pub inputs_lock_sha256: String,
}

impl Identity {
    pub fn parse(raw: &str) -> Result<Identity, String> {
        let file: IdentityFile = serde_json::from_str(raw).map_err(|e| format!("identity: {e}"))?;
        let value = serde_json::to_value(&file).expect("identity");
        Self::build(file, &value, VERSION)
    }

    pub(crate) fn from_value(value: &Value) -> Result<Identity, String> {
        Self::from_value_for_version(value, VERSION)
    }

    fn from_value_for_version(value: &Value, expected_version: &str) -> Result<Identity, String> {
        let file: IdentityFile = serde_json::from_value(value.clone()).map_err(|e| format!("identity: {e}"))?;
        Self::build(file, value, expected_version)
    }

    #[cfg(test)]
    pub(super) fn from_corpus(value: &Value, expected_version: &str) -> Result<Identity, String> {
        Self::from_value_for_version(value, expected_version)
    }

    fn build(file: IdentityFile, value: &Value, expected_version: &str) -> Result<Identity, String> {
        for (name, expected) in [
            ("schema", file.schema == IDENTITY_SCHEMA),
            ("target", file.target == TARGET),
            ("mode", file.mode == MODE),
            ("product_version", file.product_version == expected_version),
        ] {
            if !expected {
                return Err(format!("identity: {name}"));
            }
        }
        if !is_id(&file.product_id) {
            return Err("identity: product_id".to_string());
        }
        if file.profile_id != file.product_id {
            return Err("identity: profile_id != product_id".to_string());
        }
        if !is_application_id(&file.application_id) {
            return Err("identity: application_id".to_string());
        }
        if !is_hex32(&file.bundle_id) {
            return Err("identity: bundle_id".to_string());
        }
        for name in [
            "client_profile_sha256",
            "registry_sha256",
            "frontend_input_sha256",
            "inputs_lock_sha256",
        ] {
            if value[name].as_str().is_none_or(|s| !is_hex64(s)) {
                return Err(format!("identity: {name}"));
            }
        }
        Ok(Identity {
            schema: file.schema,
            bundle_id: file.bundle_id,
            product_id: file.product_id,
            application_id: file.application_id,
            product_version: file.product_version,
            target: file.target,
            mode: file.mode,
            profile_id: file.profile_id,
            client_profile_sha256: file.client_profile_sha256,
            registry_sha256: file.registry_sha256,
            frontend_input_sha256: file.frontend_input_sha256,
            inputs_lock_sha256: file.inputs_lock_sha256,
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ManifestFile {
    schema: String,
    identity: Value,
    refs: RefsFile,
    files: Vec<FileEntryFile>,
    licenses: Vec<LicenseFile>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RefsFile {
    client_profile: Value,
    draft_policy: Value,
    connection_policy: Value,
    registry: Value,
    frontend: Value,
    python: Value,
    guardian: Value,
    bootstrap: Value,
    host: Value,
    runtime_artifacts: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FileEntryFile {
    path: String,
    sha256: String,
    size: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LicenseFile {
    name: String,
    path: String,
    sha256: String,
}

#[derive(PartialEq, Eq)]
pub struct FileEntry {
    pub path: String,
    pub sha256: String,
    pub size: u64,
}

#[derive(PartialEq, Eq)]
pub struct LicenseEntry {
    pub name: String,
    pub path: String,
    pub sha256: String,
}

pub struct ProductManifest {
    pub identity: Identity,
    pub client_profile: String,
    pub draft_policy: String,
    pub connection_policy: String,
    pub registry: String,
    pub frontend: String,
    pub files: Vec<FileEntry>,
    pub licenses: Vec<LicenseEntry>,
}

impl ProductManifest {
    pub fn parse(raw: &str) -> Result<ProductManifest, String> {
        Self::parse_with_identity(raw, Identity::from_value)
    }

    #[cfg(test)]
    pub(super) fn parse_corpus(raw: &str, expected_version: &str) -> Result<ProductManifest, String> {
        Self::parse_with_identity(raw, |value| Identity::from_corpus(value, expected_version))
    }

    fn parse_with_identity(
        raw: &str,
        parse_identity: impl FnOnce(&Value) -> Result<Identity, String>,
    ) -> Result<ProductManifest, String> {
        let file: ManifestFile = serde_json::from_str(raw).map_err(|e| format!("manifest: {e}"))?;
        if file.schema != MANIFEST_SCHEMA {
            return Err("manifest: schema".to_string());
        }
        let identity = parse_identity(&file.identity)?;
        let client_profile = resource_ref(&file.refs.client_profile, "client_profile")?;
        let draft_policy = resource_ref(&file.refs.draft_policy, "draft_policy")?;
        let connection_policy = resource_ref(&file.refs.connection_policy, "connection_policy")?;
        let registry = resource_ref(&file.refs.registry, "registry")?;
        let frontend = resource_ref(&file.refs.frontend, "frontend")?;
        for (name, value) in [
            ("python", &file.refs.python),
            ("guardian", &file.refs.guardian),
            ("bootstrap", &file.refs.bootstrap),
            ("host", &file.refs.host),
            ("runtime_artifacts", &file.refs.runtime_artifacts),
        ] {
            if !value.is_null() {
                return Err(format!("manifest: refs.{name}"));
            }
        }
        if !file.files.windows(2).all(|w| w[0].path < w[1].path) {
            return Err("manifest: files не отсортированы".to_string());
        }
        if !file.licenses.windows(2).all(|w| w[0].name < w[1].name) {
            return Err("manifest: licenses не отсортированы".to_string());
        }
        for entry in &file.files {
            check_rel_path(&entry.path, "files")?;
            if entry.path == MANIFEST_FILE {
                return Err("manifest: files включает сам manifest".to_string());
            }
            if !is_hex64(&entry.sha256) {
                return Err("manifest: files.sha256".to_string());
            }
        }
        for license in &file.licenses {
            check_rel_path(&license.path, "licenses")?;
            if !is_hex64(&license.sha256) {
                return Err("manifest: licenses.sha256".to_string());
            }
        }
        Ok(ProductManifest {
            identity,
            client_profile,
            draft_policy,
            connection_policy,
            registry,
            frontend,
            files: file
                .files
                .into_iter()
                .map(|e| FileEntry {
                    path: e.path,
                    sha256: e.sha256,
                    size: e.size,
                })
                .collect(),
            licenses: file
                .licenses
                .into_iter()
                .map(|l| LicenseEntry {
                    name: l.name,
                    path: l.path,
                    sha256: l.sha256,
                })
                .collect(),
        })
    }
}

fn resource_ref(value: &Value, name: &str) -> Result<String, String> {
    let object = value.as_object().ok_or_else(|| format!("manifest: refs.{name}"))?;
    let keys: Vec<&str> = object.keys().map(String::as_str).collect();
    if keys.len() != 2 || !keys.contains(&"root") || !keys.contains(&"path") {
        return Err(format!("manifest: refs.{name}"));
    }
    if object["root"].as_str() != Some("resources") {
        return Err(format!("manifest: refs.{name}.root"));
    }
    let path = object["path"]
        .as_str()
        .ok_or_else(|| format!("manifest: refs.{name}.path"))?;
    check_rel_path(path, &format!("refs.{name}"))?;
    Ok(path.to_string())
}

pub(crate) fn check_rel_path(path: &str, what: &str) -> Result<(), String> {
    if path.is_empty()
        || path.starts_with('/')
        || path
            .split('/')
            .any(|segment| segment.is_empty() || segment == "." || segment == "..")
    {
        return Err(format!("manifest: {what}.path"));
    }
    Ok(())
}

fn is_id(value: &str) -> bool {
    value.len() <= 64
        && value
            .bytes()
            .next()
            .is_some_and(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' || b == b'-')
}

fn is_application_id(value: &str) -> bool {
    value.len() <= 253
        && value.split('.').count() >= 2
        && value.split('.').all(|part| {
            !part.is_empty()
                && part.len() <= 63
                && part.as_bytes()[0].is_ascii_alphanumeric()
                && part.as_bytes()[part.len() - 1].is_ascii_alphanumeric()
                && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
        })
}

fn is_hex64(value: &str) -> bool {
    value.len() == 64 && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn is_hex32(value: &str) -> bool {
    value.len() == 32 && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn identity_json() -> String {
        serde_json::json!({
            "schema": "serafima.remote-identity/1",
            "bundle_id": "0123456789abcdef0123456789abcdef",
            "product_id": "ui-base",
            "application_id": "dev.serafima.remote.base",
            "product_version": VERSION,
            "target": "aarch64-apple-darwin",
            "mode": "remote",
            "profile_id": "ui-base",
            "client_profile_sha256": "a".repeat(64),
            "registry_sha256": "b".repeat(64),
            "frontend_input_sha256": "c".repeat(64),
            "inputs_lock_sha256": "d".repeat(64),
        })
        .to_string()
    }

    #[test]
    fn valid_identity_accepted() {
        assert!(Identity::parse(&identity_json()).is_ok());
    }

    #[test]
    fn production_and_independent_product_ids_are_accepted() {
        for (product, application) in [
            ("assistant", "dev.serafima.next"),
            ("other_product-2", "com.Example.Other-2"),
            ("1", "org.example.client"),
        ] {
            let mut value: Value = serde_json::from_str(&identity_json()).unwrap();
            value["product_id"] = serde_json::json!(product);
            value["profile_id"] = serde_json::json!(product);
            value["application_id"] = serde_json::json!(application);
            assert!(Identity::from_value(&value).is_ok(), "{product}/{application}");
        }
    }

    #[test]
    fn product_id_shape_and_length_are_enforced() {
        for product in [
            "".to_string(),
            "Upper".to_string(),
            "space id".to_string(),
            "../state".to_string(),
            "_first".to_string(),
            "-first".to_string(),
            "сима".to_string(),
            "a".repeat(65),
        ] {
            let mut value: Value = serde_json::from_str(&identity_json()).unwrap();
            value["product_id"] = serde_json::json!(product);
            value["profile_id"] = value["product_id"].clone();
            assert!(Identity::from_value(&value).is_err(), "{}", value["product_id"]);
        }
        let mut value: Value = serde_json::from_str(&identity_json()).unwrap();
        value["product_id"] = serde_json::json!("a".repeat(64));
        value["profile_id"] = value["product_id"].clone();
        assert!(Identity::from_value(&value).is_ok());
    }

    #[test]
    fn bundle_identifier_rejects_paths_spaces_and_malformed_dns_labels() {
        for application in [
            "".to_string(),
            "single".to_string(),
            ".dev.serafima".to_string(),
            "dev.serafima.".to_string(),
            "dev..serafima".to_string(),
            "dev.serafima/a".to_string(),
            "dev.serafima\\a".to_string(),
            "dev.serafima app".to_string(),
            "dev.serafima_app".to_string(),
            "ru.сима".to_string(),
            "ru.-app".to_string(),
            "ru.app-".to_string(),
            format!("ru.{}", "a".repeat(64)),
            vec!["a".repeat(63); 4].join("."),
        ] {
            let mut value: Value = serde_json::from_str(&identity_json()).unwrap();
            value["application_id"] = serde_json::json!(application);
            assert!(Identity::from_value(&value).is_err(), "{}", value["application_id"]);
        }
    }

    #[test]
    fn identity_rejections() {
        let mutate = |field: &str, value: Value| {
            let mut v: Value = serde_json::from_str(&identity_json()).expect("json");
            v[field] = value;
            v.to_string()
        };
        let cases: Vec<(String, &str)> = vec![
            (mutate("schema", serde_json::json!("x")), "schema"),
            (mutate("target", serde_json::json!("x86_64-apple-darwin")), "target"),
            (mutate("mode", serde_json::json!("service")), "mode"),
            (
                mutate("product_version", serde_json::json!(format!("{VERSION}-other"))),
                "version",
            ),
            (mutate("product_id", serde_json::json!("unknown")), "product_id"),
            (
                mutate("application_id", serde_json::json!("dev.serafima/serafima")),
                "application_id",
            ),
            (mutate("bundle_id", serde_json::json!("0123")), "bundle_id"),
            (
                mutate("registry_sha256", serde_json::json!("A".repeat(64))),
                "digest uppercase",
            ),
        ];
        for (raw, why) in cases {
            assert!(Identity::parse(&raw).is_err(), "ожидался reject: {why}");
        }
    }

    #[test]
    fn identity_rejects_unknown_and_missing_fields() {
        let value: Value = serde_json::from_str(&identity_json()).expect("json");
        let mut extra = value.clone();
        extra["extra"] = serde_json::json!("x");
        assert!(Identity::from_value(&extra).is_err());
        let mut missing = value.clone();
        missing.as_object_mut().expect("obj").remove("registry_sha256");
        assert!(Identity::from_value(&missing).is_err());
        let mut bool_digest = value;
        bool_digest["registry_sha256"] = serde_json::json!(true);
        assert!(Identity::from_value(&bool_digest).is_err());
    }

    fn manifest_json() -> Value {
        serde_json::json!({
            "schema": "serafima.remote-product/2",
            "identity": serde_json::from_str::<Value>(&identity_json()).expect("identity"),
            "refs": {
                "client_profile": {"root": "resources", "path": "payload/client.json"},
                "draft_policy": {"root":"resources","path":"payload/draft-policy.json"},
                "connection_policy": {"root":"resources","path":"payload/connection-policy.json"},
                "registry": {"root": "resources", "path": "payload/registry.generated.ts"},
                "frontend": {"root": "resources", "path": "payload/frontend"},
                "python": null, "guardian": null, "bootstrap": null, "host": null, "runtime_artifacts": null
            },
            "files": [
                {"path": "payload/client.json", "sha256": "a".repeat(64), "size": 2}
            ],
            "licenses": [
                {"name": "LICENSE", "path": "licenses/LICENSE.txt", "sha256": "b".repeat(64)}
            ]
        })
    }

    #[test]
    fn valid_manifest_accepted() {
        assert!(ProductManifest::parse(&manifest_json().to_string()).is_ok());
    }

    #[test]
    fn manifest_rejections() {
        let base = manifest_json();
        let mut wrong_schema = base.clone();
        wrong_schema["schema"] = serde_json::json!("other");
        let mut bad_root = base.clone();
        bad_root["refs"]["client_profile"]["root"] = serde_json::json!("bundle");
        let mut nonnull_ref = base.clone();
        nonnull_ref["refs"]["python"] = serde_json::json!({"root": "resources", "path": "python/bin"});
        let mut self_file = base.clone();
        self_file["files"].as_array_mut().expect("arr").insert(
            0,
            serde_json::json!({"path": "product-manifest.json", "sha256": "a".repeat(64), "size": 1}),
        );
        let mut extra_field = base.clone();
        extra_field["extra"] = serde_json::json!("x");
        let mut bool_size = base.clone();
        bool_size["files"][0]["size"] = serde_json::json!(true);
        let mut path_escape = base.clone();
        path_escape["files"][0]["path"] = serde_json::json!("../secrets/key.pem");
        let mut absolute_path = base.clone();
        absolute_path["files"][0]["path"] = serde_json::json!("/etc/passwd");
        let mut unsorted = base.clone();
        unsorted["files"].as_array_mut().expect("arr").insert(
            0,
            serde_json::json!({"path": "ui/index.html", "sha256": "a".repeat(64), "size": 1}),
        );
        let mut bad_digest = base.clone();
        bad_digest["files"][0]["sha256"] = serde_json::json!("z".repeat(64));
        let cases = [
            ("wrong_schema", wrong_schema),
            ("bad_root", bad_root),
            ("self_file", self_file),
            ("nonnull_ref", nonnull_ref),
            ("extra_field", extra_field),
            ("bool_size", bool_size),
            ("path_escape", path_escape),
            ("absolute_path", absolute_path),
            ("unsorted", unsorted),
            ("bad_digest", bad_digest),
        ];
        for (why, value) in cases {
            assert!(
                ProductManifest::parse(&value.to_string()).is_err(),
                "ожидался reject: {why}"
            );
        }
    }

    #[test]
    fn rel_paths_rejected() {
        for path in ["/etc/passwd", "a/../b", "a/./b", "a//b", "a/", ""] {
            assert!(check_rel_path(path, "x").is_err(), "path {path}");
        }
        assert!(check_rel_path("payload/a.json", "x").is_ok());
    }
}

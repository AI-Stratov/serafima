//! Первичная настройка подключения с публикацией config после проверки сервера.

use std::collections::BTreeSet;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use serde::Deserialize;
use serde_json::{Value, json};

use crate::ui::UiError;
use crate::ui::bindings::ClientProfile;
use crate::ui::config::UiConfig;

const MAX_INPUT: usize = 16_384;
static NEXT_DIRECTORY: AtomicU64 = AtomicU64::new(0);

#[derive(Deserialize, serde::Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
struct OptionalAvailabilityBinding {
    client_instance_id: String,
    binding: String,
    instance_id: String,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(tag = "schema", deny_unknown_fields)]
enum ConnectionPolicyFields {
    #[serde(rename = "serafima.remote-connection-policy/1")]
    Legacy {
        client_profile_sha256: String,
        optional_availability_bindings: Vec<OptionalAvailabilityBinding>,
    },
    #[serde(rename = "serafima.remote-connection-policy/2")]
    Protocols {
        client_profile_sha256: String,
        optional_availability_bindings: Vec<OptionalAvailabilityBinding>,
        min_native_version: String,
        required_protocols: Vec<String>,
    },
}

#[derive(Deserialize, serde::Serialize)]
#[serde(transparent)]
pub struct ConnectionPolicy(ConnectionPolicyFields);

impl ConnectionPolicy {
    pub fn parse(raw: &str, profile_json: &str) -> Result<Self, UiError> {
        let policy: Self =
            serde_json::from_value(crate::ui::draft_policy::strict_json(raw.as_bytes()).map_err(|_| storage_error())?)
                .map_err(|_| storage_error())?;
        policy.validate(profile_json)?;
        Ok(policy)
    }

    fn validate(&self, profile_json: &str) -> Result<(), UiError> {
        if let ConnectionPolicyFields::Protocols { min_native_version, .. } = &self.0
            && !crate::ui::draft_policy::supported_native_minimum(min_native_version, "0.1.2")
        {
            return Err(storage_error());
        }
        self.text_protocol()?;
        let (profile_sha256, references) = self.parts();
        if profile_sha256 != crate::ui::draft_policy::sha256(profile_json.as_bytes())
            || references.len() > 16
            || references.windows(2).any(|pair| pair[0] >= pair[1])
        {
            return Err(storage_error());
        }
        let profile: Value = serde_json::from_str(profile_json).map_err(|_| storage_error())?;
        let instances = profile
            .get("client_instances")
            .and_then(Value::as_array)
            .ok_or_else(storage_error)?;
        for reference in references {
            let id = |value: &str| {
                !value.is_empty()
                    && value.len() <= 64
                    && value
                        .bytes()
                        .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_' || byte == b'-')
            };
            if !id(&reference.client_instance_id) || !id(&reference.instance_id) || reference.binding != "availability"
            {
                return Err(storage_error());
            }
            let selected = instances
                .iter()
                .filter(|instance| instance["instance_id"].as_str() == Some(&reference.client_instance_id))
                .collect::<Vec<_>>();
            if selected.len() != 1 || selected[0]["module_id"] != "workspace-ui" {
                return Err(storage_error());
            }
            let binding = &selected[0]["bindings"][&reference.binding];
            if binding["endpoint"] != "primary" || binding["instance_id"].as_str() != Some(&reference.instance_id) {
                return Err(storage_error());
            }
        }
        Ok(())
    }

    fn parts(&self) -> (&str, &[OptionalAvailabilityBinding]) {
        match &self.0 {
            ConnectionPolicyFields::Legacy {
                client_profile_sha256,
                optional_availability_bindings,
            }
            | ConnectionPolicyFields::Protocols {
                client_profile_sha256,
                optional_availability_bindings,
                ..
            } => (client_profile_sha256, optional_availability_bindings),
        }
    }

    fn requires_text(&self) -> bool {
        match &self.0 {
            ConnectionPolicyFields::Legacy { .. } => true,
            ConnectionPolicyFields::Protocols { required_protocols, .. } => !required_protocols.is_empty(),
        }
    }

    fn text_protocol(&self) -> Result<crate::text::wire::TextProtocol, UiError> {
        use crate::text::wire::TextProtocol;
        let ConnectionPolicyFields::Protocols { required_protocols, .. } = &self.0 else {
            return Ok(TextProtocol::V2);
        };
        match required_protocols.as_slice() {
            [] => Ok(TextProtocol::V2),
            [value] => match serde_json::from_value::<TextProtocol>(Value::String(value.clone())) {
                Ok(protocol @ (TextProtocol::V2 | TextProtocol::V3)) => Ok(protocol),
                _ => Err(storage_error()),
            },
            _ => Err(storage_error()),
        }
    }

    fn optional(&self, client_instance_id: &str, binding: &str, instance_id: &str) -> bool {
        self.parts().1.iter().any(|reference| {
            reference.client_instance_id == client_instance_id
                && reference.binding == binding
                && reference.instance_id == instance_id
        })
    }
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub struct Descriptor {
    schema: String,
    server_id: String,
    url: String,
    fingerprint: String,
}

impl Descriptor {
    pub fn parse(raw: &str) -> Result<Self, UiError> {
        let invalid = || UiError::new("invalid_descriptor", "Проверь данные сервера. Вставь их полностью");
        if raw.len() > MAX_INPUT {
            return Err(invalid());
        }
        let mut value: Self = serde_json::from_str(raw).map_err(|_| invalid())?;
        if value.schema != "serafima.remote-connection/1"
            || value.server_id.trim().is_empty()
            || value.server_id.chars().count() > 128
            || value.server_id.chars().any(char::is_control)
            || value.url.len() > 8192
            || !value.url.is_ascii()
            || !value.url.starts_with("wss://")
            || value
                .url
                .bytes()
                .any(|byte| byte.is_ascii_whitespace() || byte.is_ascii_control())
            || value.url.contains(['@', '?', '#', '\\'])
            || value.fingerprint.len() != 64
            || !value.fingerprint.bytes().all(|byte| byte.is_ascii_hexdigit())
        {
            return Err(invalid());
        }
        let uri = value
            .url
            .parse::<tokio_tungstenite::tungstenite::http::Uri>()
            .map_err(|_| invalid())?;
        if uri.scheme_str() != Some("wss")
            || uri.authority().is_none()
            || uri.host().is_none_or(str::is_empty)
            || uri.path() != "/ui/v1/ws"
            || uri.query().is_some()
        {
            return Err(invalid());
        }
        let authority = uri.authority().ok_or_else(invalid)?;
        let host = authority.host();
        if let Some(address) = host.strip_prefix('[').and_then(|value| value.strip_suffix(']')) {
            if address.parse::<std::net::Ipv6Addr>().is_err() {
                return Err(invalid());
            }
        } else if host.is_empty()
            || !host
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
        {
            return Err(invalid());
        }
        let rest = authority.as_str().strip_prefix(host).ok_or_else(invalid)?;
        if !rest.is_empty() {
            let port = rest.strip_prefix(':').ok_or_else(invalid)?;
            if port.is_empty()
                || !port.bytes().all(|byte| byte.is_ascii_digit())
                || port.parse::<u16>().ok().is_none_or(|port| port == 0)
            {
                return Err(invalid());
            }
        }
        value.fingerprint.make_ascii_lowercase();
        Ok(value)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ConfigureInput {
    pub descriptor: String,
    pub token: String,
}

pub struct Bootstrap {
    pub path: PathBuf,
    profile_id: String,
    required_instances: Vec<String>,
    requires_text: bool,
    text_protocol: crate::text::wire::TextProtocol,
    blocked: Option<&'static str>,
}

impl Bootstrap {
    pub fn new(path: PathBuf, profile_id: &str, profile_json: &str) -> Result<Self, UiError> {
        Self::new_internal(path, profile_id, profile_json, None)
    }

    pub fn new_with_policy(
        path: PathBuf,
        profile_id: &str,
        profile_json: &str,
        policy: &ConnectionPolicy,
    ) -> Result<Self, UiError> {
        policy.validate(profile_json)?;
        Self::new_internal(path, profile_id, profile_json, Some(policy))
    }

    fn new_internal(
        path: PathBuf,
        profile_id: &str,
        profile_json: &str,
        policy: Option<&ConnectionPolicy>,
    ) -> Result<Self, UiError> {
        if path.to_str().is_none_or(|raw| {
            raw.ends_with('/') || raw.contains("//") || raw.split('/').any(|part| matches!(part, "." | ".."))
        }) || !path.is_absolute()
        {
            return Err(storage_error());
        }
        let profile = ClientProfile::parse(profile_json)
            .map_err(|_| UiError::new("storage_unavailable", "Не удалось прочитать состав приложения"))?;
        let mut required = BTreeSet::new();
        for instance in profile.client_instances {
            for (alias, binding) in &instance.bindings {
                if binding.endpoint != "primary" {
                    return Err(storage_error());
                }
                if !policy.is_some_and(|policy| policy.optional(&instance.instance_id, alias, &binding.instance_id)) {
                    required.insert(binding.instance_id.clone());
                }
            }
        }
        Ok(Self {
            path,
            profile_id: profile_id.to_string(),
            required_instances: required.into_iter().collect(),
            requires_text: policy.is_none_or(ConnectionPolicy::requires_text),
            text_protocol: policy
                .map(ConnectionPolicy::text_protocol)
                .transpose()?
                .unwrap_or(crate::text::wire::TextProtocol::V2),
            blocked: None,
        })
    }

    pub fn blocked(mut self, issue: &'static str) -> Self {
        self.blocked = Some(issue);
        self
    }

    pub fn status(&self) -> Value {
        if let Some(issue) = self.blocked {
            return json!({"state":"blocked","issue":issue});
        }
        match fs::symlink_metadata(&self.path) {
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                json!({"state":"setup_required","issue":null})
            }
            Err(_) => json!({"state":"blocked","issue":"config_unavailable"}),
            Ok(info) if !info.is_file() || info.len() > 131_072 => json!({"state":"blocked","issue":"config_invalid"}),
            Ok(_) => match UiConfig::load_for_product(&self.path, &self.profile_id) {
                Ok(_) => json!({"state":"ready","issue":null}),
                Err(_) => json!({"state":"blocked","issue":"config_invalid"}),
            },
        }
    }

    pub async fn configure(&self, input: ConfigureInput) -> Result<Value, UiError> {
        if input.token.is_empty()
            || input.token.len() > MAX_INPUT
            || !input.token.bytes().all(|byte| (33..=126).contains(&byte))
        {
            return Err(UiError::new("bad_request", "Проверь ключ доступа"));
        }
        let descriptor = Descriptor::parse(&input.descriptor)?;
        if self.blocked.is_some() {
            return Err(storage_error());
        }
        let parent = self.path.parent().ok_or_else(storage_error)?;
        private_parent(parent)?;
        let _lock = setup_lock(parent)?;
        if self.status()["state"] != "setup_required" {
            return Err(UiError::new(
                "already_configured",
                "Подключение уже настроено. Перезапусти Серафиму",
            ));
        }
        let mut stage = Stage::create(parent)?;
        let config = UiConfig {
            server_id: descriptor.server_id,
            url: descriptor.url,
            fingerprint: descriptor.fingerprint,
            token_file: stage.path.join("access-token"),
            data_dir: stage.path.join("state"),
            product_profile_id: self.profile_id.clone(),
            text_protocol: self.text_protocol,
        };
        crate::ui::transport::check_connection(&config, &input.token, &self.required_instances, self.requires_text)
            .await?;
        persist(&mut stage, &self.path, &config, &input.token, |path| {
            File::open(path)?.sync_all()
        })?;
        Ok(json!({"status":"saved","restart_required":true}))
    }
}

fn persist(
    stage: &mut Stage,
    target: &Path,
    config: &UiConfig,
    token: &str,
    sync: impl Fn(&Path) -> std::io::Result<()>,
) -> Result<(), UiError> {
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&config.data_dir)
        .map_err(|_| storage_error())?;
    write_private(&config.token_file, token.as_bytes())?;
    let bytes = serde_json::to_vec(&json!({
        "server_id":config.server_id,"url":config.url,"fingerprint":config.fingerprint,
        "token_file":config.token_file,"data_dir":config.data_dir,"product_profile_id":config.product_profile_id,
        "text_protocol":config.text_protocol.as_str()
    }))
    .map_err(|_| storage_error())?;
    let staged_config = stage.path.join("config.json");
    write_private(&staged_config, &bytes)?;
    sync(&stage.path).map_err(|_| storage_error())?;
    fs::hard_link(&staged_config, target).map_err(|error| {
        if error.kind() == std::io::ErrorKind::AlreadyExists {
            UiError::new("already_configured", "Подключение уже настроено. Перезапусти Серафиму")
        } else {
            storage_error()
        }
    })?;
    stage.published = true;
    sync(target.parent().ok_or_else(storage_error)?).map_err(|_| unknown_error())?;
    fs::remove_file(staged_config).map_err(|_| unknown_error())?;
    sync(&stage.path).map_err(|_| unknown_error())?;
    Ok(())
}

fn storage_error() -> UiError {
    UiError::new(
        "storage_unavailable",
        "Не удалось сохранить подключение. Открой диагностику",
    )
}

fn unknown_error() -> UiError {
    UiError::new(
        "outcome_unknown",
        "Не удалось подтвердить сохранение. Перезапусти Серафиму и проверь подключение",
    )
}

fn private_parent(path: &Path) -> Result<(), UiError> {
    if !path.is_absolute()
        || path
            .components()
            .any(|part| !matches!(part, Component::RootDir | Component::Normal(_)))
    {
        return Err(storage_error());
    }
    let mut current = PathBuf::new();
    for part in path.components() {
        current.push(part);
        match fs::symlink_metadata(&current) {
            Ok(info) if info.is_dir() && !info.file_type().is_symlink() => (),
            Ok(_) => return Err(storage_error()),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                fs::DirBuilder::new()
                    .mode(0o700)
                    .create(&current)
                    .map_err(|_| storage_error())?;
            }
            Err(_) => return Err(storage_error()),
        }
    }
    if fs::metadata(path).map_err(|_| storage_error())?.permissions().mode() & 0o022 != 0 {
        return Err(storage_error());
    }
    Ok(())
}

fn setup_lock(parent: &Path) -> Result<File, UiError> {
    let path = parent.join(".connection-setup.lock");
    let file = match OpenOptions::new().create_new(true).write(true).mode(0o600).open(&path) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
            let info = fs::symlink_metadata(&path).map_err(|_| storage_error())?;
            if !info.is_file() || info.permissions().mode() & 0o077 != 0 {
                return Err(storage_error());
            }
            OpenOptions::new()
                .write(true)
                .open(&path)
                .map_err(|_| storage_error())?
        }
        Err(_) => return Err(storage_error()),
    };
    file.try_lock().map_err(|error| match error {
        std::fs::TryLockError::WouldBlock => UiError::new("setup_busy", "Подключение уже настраивается в другом окне"),
        _ => storage_error(),
    })?;
    Ok(file)
}

fn write_private(path: &Path, bytes: &[u8]) -> Result<(), UiError> {
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)
        .map_err(|_| storage_error())?;
    file.write_all(bytes)
        .and_then(|_| file.sync_all())
        .map_err(|_| storage_error())
}

struct Stage {
    path: PathBuf,
    published: bool,
}

impl Stage {
    fn create(parent: &Path) -> Result<Self, UiError> {
        for _ in 0..32 {
            let nonce = NEXT_DIRECTORY.fetch_add(1, Ordering::Relaxed);
            let path = parent.join(format!(".connection-{}-{nonce}", std::process::id()));
            match fs::DirBuilder::new().mode(0o700).create(&path) {
                Ok(()) => return Ok(Self { path, published: false }),
                Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => continue,
                Err(_) => return Err(storage_error()),
            }
        }
        Err(storage_error())
    }
}

impl Drop for Stage {
    fn drop(&mut self) {
        if !self.published {
            let _ = fs::remove_dir_all(&self.path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    #[test]
    fn sync_failure_preserves_only_published_configuration() {
        for fail_at in 0..3 {
            let parent = std::env::temp_dir().join(format!(
                "connection-publish-{}-{}",
                std::process::id(),
                NEXT_DIRECTORY.fetch_add(1, Ordering::Relaxed)
            ));
            fs::DirBuilder::new().mode(0o700).create(&parent).unwrap();
            let mut stage = Stage::create(&parent).unwrap();
            let token_path = stage.path.join("access-token");
            let config = UiConfig {
                server_id: "fixture".into(),
                url: "wss://localhost/ui/v1/ws".into(),
                fingerprint: "a".repeat(64),
                token_file: token_path.clone(),
                data_dir: stage.path.join("state"),
                product_profile_id: "assistant".into(),
                text_protocol: crate::text::wire::TextProtocol::V2,
            };
            let target = parent.join("remote.json");
            let calls = AtomicUsize::new(0);
            let error = persist(&mut stage, &target, &config, "synthetic-only-secret", |path| {
                if calls.fetch_add(1, Ordering::Relaxed) == fail_at {
                    Err(std::io::Error::other("injected fsync failure"))
                } else {
                    File::open(path)?.sync_all()
                }
            })
            .unwrap_err();
            drop(stage);
            if fail_at == 0 {
                assert_eq!(error.code, "storage_unavailable");
                assert!(!target.exists());
                assert!(!token_path.exists());
            } else {
                assert_eq!(error.code, "outcome_unknown");
                let saved = UiConfig::load_for_product(&target, "assistant").unwrap();
                assert_eq!(saved.token_file, token_path);
                assert_eq!(saved.read_token().unwrap(), "synthetic-only-secret");
                assert!(saved.data_dir.is_dir());
                assert_eq!(fs::read_dir(&saved.data_dir).unwrap().count(), 0);
                assert_eq!(
                    fs::metadata(&saved.data_dir).unwrap().permissions().mode() & 0o777,
                    0o700
                );
            }
            fs::remove_dir_all(parent).unwrap();
        }
    }
}

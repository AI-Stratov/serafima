use std::fs::{File, symlink_metadata};
use std::io::Read;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::client_state::atomic_write;

use super::config::TextConfig;
use super::wire::{Hello, MODELS_PROTOCOL, OUTCOMES_PROTOCOL};

pub const FILE_NAME: &str = "known-directory.json";
const MAX_BYTES: u64 = 16 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Binding {
    server_id: String,
    certificate_pin: String,
    text_protocol: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct DirectoryFile {
    version: u8,
    binding: Binding,
    directory: Hello,
}

pub(super) struct DirectoryCache {
    path: PathBuf,
    binding: Binding,
    value: Option<Hello>,
    persisted: Option<Hello>,
    diagnostic: Option<&'static str>,
}

impl DirectoryCache {
    pub(super) fn open(data_dir: &Path, config: &TextConfig) -> Self {
        let binding = Binding {
            server_id: config.server_id.clone(),
            certificate_pin: config
                .fingerprint
                .chars()
                .filter(char::is_ascii_hexdigit)
                .collect::<String>()
                .to_ascii_uppercase(),
            text_protocol: config.protocol.as_str().to_string(),
        };
        let mut cache = Self {
            path: data_dir.join(FILE_NAME),
            binding,
            value: None,
            persisted: None,
            diagnostic: None,
        };
        match cache.load() {
            Ok(value) => {
                cache.value = value.clone();
                cache.persisted = value;
            }
            Err(reason) => cache.report(reason),
        }
        cache
    }

    pub(super) fn value(&self) -> Option<Hello> {
        self.value.clone()
    }

    fn load(&self) -> Result<Option<Hello>, &'static str> {
        let metadata = match symlink_metadata(&self.path) {
            Ok(metadata) => metadata,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(_) => return Err("metadata_unavailable"),
        };
        if !metadata.is_file() || metadata.file_type().is_symlink() || metadata.uid() != unsafe { libc::geteuid() } {
            return Err("not_regular_file");
        }
        if metadata.len() > MAX_BYTES {
            return Err("file_too_large");
        }
        let file = File::options()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(&self.path)
            .map_err(|_| "read_unavailable")?;
        let opened = file.metadata().map_err(|_| "metadata_unavailable")?;
        if opened.dev() != metadata.dev() || opened.ino() != metadata.ino() {
            return Err("file_changed");
        }
        let mut raw = Vec::new();
        file.take(MAX_BYTES + 1)
            .read_to_end(&mut raw)
            .map_err(|_| "read_unavailable")?;
        if raw.len() as u64 > MAX_BYTES {
            return Err("file_too_large");
        }
        let stored: DirectoryFile = serde_json::from_slice(&raw).map_err(|_| "invalid_json")?;
        if stored.version != 1 {
            return Err("unsupported_version");
        }
        if stored.binding.server_id != self.binding.server_id
            || stored.binding.certificate_pin != self.binding.certificate_pin
        {
            return Err("binding_mismatch");
        }
        stored
            .directory
            .validate_directory(&stored.binding.server_id)
            .map_err(|_| "invalid_directory")?;
        if stored.binding.text_protocol != self.binding.text_protocol {
            return if stored.binding.text_protocol == OUTCOMES_PROTOCOL && self.binding.text_protocol == MODELS_PROTOCOL
            {
                Ok(None)
            } else {
                Err("binding_mismatch")
            };
        }
        Ok(Some(stored.directory))
    }

    pub(super) fn remember(&mut self, hello: &Hello) {
        if self.binding.certificate_pin.len() != 64 {
            self.report("invalid_pin_binding");
            return;
        }
        if hello.validate_directory(&self.binding.server_id).is_err() {
            self.report("invalid_directory");
            return;
        }
        self.value = Some(hello.clone());
        if self.persisted.as_ref() == Some(hello) {
            return;
        }
        match self.persist(hello) {
            Ok(()) => {
                self.persisted = Some(hello.clone());
                self.diagnostic = None;
            }
            Err(reason) => {
                self.persisted = None;
                self.report(reason);
            }
        }
    }

    fn persist(&self, hello: &Hello) -> Result<(), &'static str> {
        let raw = serde_json::to_vec(&DirectoryFile {
            version: 1,
            binding: self.binding.clone(),
            directory: hello.clone(),
        })
        .map_err(|_| "encode_failed")?;
        if raw.len() as u64 > MAX_BYTES {
            return Err("file_too_large");
        }
        let temporary = self.path.with_file_name(format!(".{FILE_NAME}_tmp"));
        match symlink_metadata(&temporary) {
            Ok(metadata) => {
                if !metadata.is_file() || metadata.file_type().is_symlink() {
                    return Err("temporary_not_regular");
                }
                std::fs::remove_file(&temporary).map_err(|_| "temporary_unavailable")?;
            }
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err("temporary_unavailable"),
        }
        atomic_write(&self.path, &raw).map_err(|_| "write_failed")
    }

    fn report(&mut self, reason: &'static str) {
        if self.diagnostic != Some(reason) {
            eprintln!("text directory cache: {reason}");
            self.diagnostic = Some(reason);
        }
    }
}

pub(crate) fn validate_readonly(config: &TextConfig) -> Result<(), String> {
    crate::client_state::validate_atomic_temporary(&config.data_dir.join(FILE_NAME))?;
    let cache = DirectoryCache::open(&config.data_dir, config);
    match cache.diagnostic {
        Some(reason) => Err(format!("Сохранённый каталог разговоров недоступен: {reason}")),
        None => Ok(()),
    }
}
#[cfg(test)]
mod tests {
    use super::super::store::{OUTBOX_FILE, Store};
    use super::super::wire::{Conversation, Mode, Mutation, TextProtocol};
    use super::*;
    use serde_json::json;
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::sync::atomic::{AtomicU64, Ordering};

    static NEXT: AtomicU64 = AtomicU64::new(1);

    fn fixture() -> (PathBuf, TextConfig) {
        let root = std::env::temp_dir().join(format!(
            "directory-cache-{}-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&root).unwrap();
        let config = TextConfig {
            server_id: "server".into(),
            url: "wss://localhost/ws".into(),
            fingerprint: "ab".repeat(32),
            token_file: root.join("unused-token"),
            data_dir: root.clone(),
            protocol: TextProtocol::V2,
        };
        (root, config)
    }

    fn hello(title: &str) -> Hello {
        Hello {
            server_id: "server".into(),
            conversations: vec![Conversation {
                conversation_id: "a".into(),
                title: title.into(),
            }],
            default_conversation_id: "a".into(),
        }
    }

    #[test]
    fn roundtrip_identity_binding_and_identical_directory_do_not_touch_outbox() {
        let (root, config) = fixture();
        let mut store = Store::open(&root).unwrap();
        let command = store
            .append(
                "server",
                Mutation::Submit {
                    conversation_id: "a".into(),
                    input_id: "in-1".into(),
                    text: "pending".into(),
                    mode: Mode::Queued,
                    target_turn_id: None,
                    model_ref: None,
                },
            )
            .unwrap();
        let outbox = std::fs::read(root.join(OUTBOX_FILE)).unwrap();
        let mut cache = DirectoryCache::open(store.data_dir(), &config);
        cache.remember(&hello("First"));
        let inode = std::fs::metadata(&cache.path).unwrap().ino();
        assert_eq!(
            std::fs::metadata(&cache.path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        std::fs::create_dir(root.join(format!(".{FILE_NAME}_tmp"))).unwrap();
        cache.remember(&hello("First"));
        assert_eq!(cache.diagnostic, None);
        assert_eq!(std::fs::metadata(&cache.path).unwrap().ino(), inode);
        let mut equivalent = config.clone();
        equivalent.fingerprint = vec!["AB"; 32].join(":");
        assert_eq!(DirectoryCache::open(&root, &equivalent).value(), Some(hello("First")));
        let mut different = config.clone();
        different.server_id = "foreign".into();
        assert!(DirectoryCache::open(&root, &different).value().is_none());
        let mut different = config.clone();
        different.fingerprint = "cd".repeat(32);
        assert!(DirectoryCache::open(&root, &different).value().is_none());
        different = config.clone();
        different.protocol = TextProtocol::V1;
        assert!(DirectoryCache::open(&root, &different).value().is_none());
        std::fs::remove_dir(root.join(format!(".{FILE_NAME}_tmp"))).unwrap();
        let replacement = Hello {
            server_id: "server".into(),
            conversations: vec![Conversation {
                conversation_id: "b".into(),
                title: "Replacement".into(),
            }],
            default_conversation_id: "b".into(),
        };
        cache.remember(&replacement);
        assert_eq!(DirectoryCache::open(&root, &config).value(), Some(replacement));
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), outbox);
        assert_eq!(store.commands(), &[command]);
        assert_eq!(store.last_local_seq(), 1);
        drop(store);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn malformed_cache_is_soft_and_does_not_prevent_outbox_reopen() {
        let (root, config) = fixture();
        let mut cache = DirectoryCache::open(&root, &config);
        assert!(cache.value().is_none());
        cache.remember(&hello("Valid"));
        let valid: serde_json::Value = serde_json::from_slice(&std::fs::read(&cache.path).unwrap()).unwrap();
        let mut invalid = Vec::new();
        for kind in ["version", "duplicate", "default", "server", "unknown"] {
            let mut value = valid.clone();
            match kind {
                "version" => value["version"] = json!(2),
                "duplicate" => {
                    value["directory"]["conversations"] = json!([
                        {"conversation_id":"a","title":"First"},{"conversation_id":"a","title":"Duplicate"}
                    ])
                }
                "default" => value["directory"]["default_conversation_id"] = json!("absent"),
                "server" => value["directory"]["server_id"] = json!("foreign"),
                _ => value["directory"]["capability"] = json!(true),
            }
            invalid.push(serde_json::to_vec(&value).unwrap());
        }
        invalid.extend([Vec::new(), b"{".to_vec(), b"null".to_vec()]);
        for raw in invalid {
            std::fs::write(&cache.path, &raw).unwrap();
            let store = Store::open(&root).unwrap();
            assert!(DirectoryCache::open(store.data_dir(), &config).value().is_none());
            assert!(store.commands().is_empty());
            assert_eq!(store.last_local_seq(), 0);
            assert_eq!(std::fs::read(&cache.path).unwrap(), raw);
        }
        let mut replacement = DirectoryCache::open(&root, &config);
        replacement.remember(&hello("Replacement"));
        assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello("Replacement")));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn v2_to_v3_expires_only_derived_cache_until_new_hello_is_persisted() {
        let (root, config) = fixture();
        let mut store = Store::open(&root).unwrap();
        let command = store
            .append(
                "server",
                Mutation::Submit {
                    conversation_id: "a".into(),
                    input_id: "in-1".into(),
                    text: "pending".into(),
                    mode: Mode::Queued,
                    target_turn_id: None,
                    model_ref: None,
                },
            )
            .unwrap();
        let outbox = std::fs::read(root.join(OUTBOX_FILE)).unwrap();
        let draft = b"retained draft bytes";
        std::fs::write(root.join("drafts.json"), draft).unwrap();
        DirectoryCache::open(&root, &config).remember(&hello("V2"));
        let previous = std::fs::read(root.join(FILE_NAME)).unwrap();
        let mut upgraded = config.clone();
        upgraded.protocol = TextProtocol::V3;
        validate_readonly(&upgraded).unwrap();
        let mut cache = DirectoryCache::open(&root, &upgraded);
        assert_eq!(cache.value(), None);
        assert_eq!(cache.diagnostic, None);
        assert_eq!(std::fs::read(root.join(FILE_NAME)).unwrap(), previous);
        let mut invalid = hello("Invalid");
        invalid.default_conversation_id = "absent".into();
        cache.remember(&invalid);
        assert_eq!(cache.diagnostic, Some("invalid_directory"));
        assert_eq!(std::fs::read(root.join(FILE_NAME)).unwrap(), previous);
        cache.remember(&hello("V2"));
        assert_eq!(cache.diagnostic, None);
        assert_eq!(DirectoryCache::open(&root, &upgraded).value(), Some(hello("V2")));
        validate_readonly(&upgraded).unwrap();
        assert!(validate_readonly(&config).is_err());
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), outbox);
        assert_eq!(std::fs::read(root.join("drafts.json")).unwrap(), draft);
        assert_eq!(store.commands(), &[command]);
        assert_eq!(store.last_local_seq(), 1);
        drop(store);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn forward_cache_expiration_preserves_identity_schema_and_hello_refusals() {
        let (root, config) = fixture();
        DirectoryCache::open(&root, &config).remember(&hello("V2"));
        let path = root.join(FILE_NAME);
        let valid: serde_json::Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        let mut upgraded = config.clone();
        upgraded.protocol = TextProtocol::V3;
        for kind in [
            "server",
            "pin",
            "version",
            "foreign_hello",
            "duplicate",
            "default",
            "v1",
            "future",
            "extra",
        ] {
            let mut value = valid.clone();
            match kind {
                "server" => value["binding"]["server_id"] = json!("foreign"),
                "pin" => value["binding"]["certificate_pin"] = json!("CD".repeat(32)),
                "version" => value["version"] = json!(2),
                "foreign_hello" => value["directory"]["server_id"] = json!("foreign"),
                "duplicate" => {
                    value["directory"]["conversations"] = json!([
                        {"conversation_id":"a","title":"First"},{"conversation_id":"a","title":"Duplicate"}
                    ])
                }
                "default" => value["directory"]["default_conversation_id"] = json!("absent"),
                "v1" => value["binding"]["text_protocol"] = json!("serafima.text.v1"),
                "future" => value["binding"]["text_protocol"] = json!("serafima.text.v4"),
                _ => value["binding"]["extra"] = json!(true),
            }
            let raw = serde_json::to_vec(&value).unwrap();
            std::fs::write(&path, &raw).unwrap();
            assert!(validate_readonly(&upgraded).is_err(), "{kind}");
            assert_eq!(std::fs::read(&path).unwrap(), raw);
        }
        std::fs::write(&path, b"{").unwrap();
        assert!(validate_readonly(&upgraded).is_err());
        assert_eq!(std::fs::read(&path).unwrap(), b"{");
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn nonregular_and_oversize_files_are_not_adopted() {
        let (root, config) = fixture();
        let path = root.join(FILE_NAME);
        std::fs::create_dir(&path).unwrap();
        assert!(DirectoryCache::open(&root, &config).value().is_none());
        std::fs::remove_dir(&path).unwrap();
        let outside = root.join("sentinel");
        std::fs::write(&outside, "outside bytes").unwrap();
        symlink(&outside, &path).unwrap();
        let mut cache = DirectoryCache::open(&root, &config);
        assert!(cache.value().is_none());
        cache.remember(&hello("Authenticated replacement"));
        assert!(!symlink_metadata(&path).unwrap().file_type().is_symlink());
        assert_eq!(std::fs::read_to_string(&outside).unwrap(), "outside bytes");
        File::create(&path).unwrap().set_len(MAX_BYTES + 1).unwrap();
        assert!(DirectoryCache::open(&root, &config).value().is_none());
        let store = Store::open(&root).unwrap();
        assert!(store.commands().is_empty());
        drop(store);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_write_preserves_previous_bytes_and_can_retry() {
        let (root, config) = fixture();
        let mut cache = DirectoryCache::open(&root, &config);
        cache.remember(&hello("Before"));
        let previous = std::fs::read(&cache.path).unwrap();
        let outside = root.join("outside");
        std::fs::write(&outside, "untouched").unwrap();
        let temporary = root.join(format!(".{FILE_NAME}_tmp"));
        symlink(&outside, &temporary).unwrap();
        cache.remember(&hello("After"));
        assert_eq!(cache.value(), Some(hello("After")));
        assert_eq!(cache.diagnostic, Some("temporary_not_regular"));
        assert_eq!(std::fs::read(&cache.path).unwrap(), previous);
        assert_eq!(std::fs::read_to_string(&outside).unwrap(), "untouched");
        assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello("Before")));
        std::fs::remove_file(&temporary).unwrap();
        std::fs::write(&temporary, "interrupted write").unwrap();
        cache.remember(&hello("After"));
        assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello("After")));
        assert_eq!(cache.diagnostic, None);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn directory_over_cache_limit_remains_available_in_memory() {
        let (root, config) = fixture();
        let mut cache = DirectoryCache::open(&root, &config);
        cache.remember(&hello("Before"));
        let previous = std::fs::read(&cache.path).unwrap();
        let large = hello(&"a".repeat(MAX_BYTES as usize));
        cache.remember(&large);
        assert_eq!(cache.value.as_ref(), Some(&large));
        assert_eq!(cache.diagnostic, Some("file_too_large"));
        assert_eq!(std::fs::read(&cache.path).unwrap(), previous);
        assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello("Before")));
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn uncertain_rename_requires_rewrite_of_the_prior_or_same_directory() {
        for title in ["A", "B"] {
            let (root, config) = fixture();
            let mut cache = DirectoryCache::open(&root, &config);
            cache.remember(&hello("A"));
            std::fs::set_permissions(&root, std::fs::Permissions::from_mode(0o300)).unwrap();
            cache.remember(&hello("B"));
            std::fs::set_permissions(&root, std::fs::Permissions::from_mode(0o700)).unwrap();
            assert_eq!(cache.diagnostic, Some("write_failed"));
            assert_eq!(cache.value(), Some(hello("B")));
            assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello("B")));
            cache.remember(&hello(title));
            assert_eq!(cache.value(), Some(hello(title)));
            assert_eq!(DirectoryCache::open(&root, &config).value(), Some(hello(title)));
            assert_eq!(cache.diagnostic, None);
            std::fs::remove_dir_all(root).unwrap();
        }
    }
}

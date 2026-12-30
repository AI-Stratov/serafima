use std::collections::BTreeMap;
use std::io::Write;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::draft_policy::{Binding, Policy, sha256, strict_json};
#[cfg(test)]
use super::draft_policy::digest;
use super::draft_transition::{Legacy, State};
#[cfg(test)]
use super::draft_transition::{RecoveryInput, RecoveryReceipt};

pub const FILE_NAME: &str = "drafts.json";
const MAX_BYTES: u64 = 256 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DraftKey {
    pub owner: String,
    pub surface: String,
    pub context_contract: String,
    pub scope_key: String,
}

impl DraftKey {
    pub fn canonical(&self) -> String {
        [
            self.owner.as_str(),
            self.surface.as_str(),
            self.context_contract.as_str(),
            self.scope_key.as_str(),
        ]
        .join("\u{1f}")
    }

    pub fn parse(raw: &str) -> Option<Self> {
        let fields = raw.splitn(4, '\u{1f}').collect::<Vec<_>>();
        if fields.len() != 4
            || fields[..3]
                .iter()
                .any(|field| field.is_empty() || field.chars().any(char::is_control))
        {
            return None;
        }
        Some(Self {
            owner: fields[0].into(),
            surface: fields[1].into(),
            context_contract: fields[2].into(),
            scope_key: fields[3].into(),
        })
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DraftEntry {
    pub value: Value,
    pub draft_schema_version: String,
}

#[derive(Clone)]
enum Format {
    Legacy(Legacy),
    Current(Box<State>),
}

pub struct Drafts {
    path: PathBuf,
    state: Format,
    fingerprint: Option<String>,
    transition_pending: bool,
    poisoned: Option<String>,
}

type Image = crate::client_state::StateImage;

fn read_image(path: &Path) -> Result<Option<Image>, String> {
    crate::client_state::read_state_file(path, MAX_BYTES)
}

fn decode(bytes: &[u8]) -> Result<Format, String> {
    let raw = strict_json(bytes)?;
    match raw.get("version").and_then(Value::as_u64) {
        Some(1) => {
            let legacy: Legacy = serde_json::from_value(raw).map_err(|_| "Файл черновиков повреждён")?;
            Ok(Format::Legacy(legacy))
        }
        Some(2) => {
            let current: State = serde_json::from_value(raw).map_err(|_| "Файл черновиков повреждён")?;
            current.validate()?;
            Ok(Format::Current(Box::new(current)))
        }
        _ => Err("Версия черновиков не поддерживается".into()),
    }
}

fn image_hash(image: &Option<Image>) -> Option<String> {
    image.as_ref().map(|image| sha256(&image.bytes))
}

impl Drafts {
    pub fn validate_readonly(data_dir: &Path) -> Result<(), String> {
        crate::client_state::validate_atomic_temporary(&data_dir.join(FILE_NAME))?;
        if let Some(image) = read_image(&data_dir.join(FILE_NAME))? {
            decode(&image.bytes)?;
        }
        Ok(())
    }

    pub fn open(data_dir: &Path) -> Result<Self, String> {
        let path = data_dir.join(FILE_NAME);
        let image = read_image(&path)?;
        let state = match &image {
            Some(image) => match decode(&image.bytes)? {
                Format::Legacy(legacy) => Format::Legacy(legacy),
                Format::Current(_) => return Err("Нужен актуальный состав приложения для черновиков".into()),
            },
            None => Format::Legacy(Legacy {
                version: 1,
                drafts: BTreeMap::new(),
            }),
        };
        Ok(Self {
            path,
            state,
            fingerprint: image_hash(&image),
            transition_pending: false,
            poisoned: None,
        })
    }

    pub(crate) fn prepare_cohort(
        data_dir: &Path,
        binding: Binding,
        policy_json: &str,
        policy: &Policy,
    ) -> Result<Self, String> {
        binding.validate()?;
        let path = data_dir.join(FILE_NAME);
        crate::client_state::validate_atomic_temporary(&path)?;
        let image = read_image(&path)?;
        let mut transition_pending = false;
        let state = match &image {
            Some(image) => match decode(&image.bytes)? {
                Format::Current(current) => {
                    if current.binding != binding {
                        return Err("Черновики относятся к другому подключению".into());
                    }
                    *current
                }
                Format::Legacy(_) => {
                    transition_pending = true;
                    State::transition(&image.bytes, image.mode, binding, policy_json, policy)?
                }
            },
            None => State::empty(binding),
        };
        Ok(Self {
            path,
            state: Format::Current(Box::new(state)),
            fingerprint: image_hash(&image),
            transition_pending,
            poisoned: None,
        })
    }

    pub fn commit_transition(&mut self) -> Result<(), String> {
        if self.transition_pending {
            self.publish(self.state.clone())?;
        }
        Ok(())
    }

    pub fn read_checked(&self, key: &DraftKey) -> Result<Option<&DraftEntry>, String> {
        if let Some(error) = &self.poisoned {
            return Err(error.clone());
        }
        match &self.state {
            Format::Legacy(legacy) => Ok(legacy.drafts.get(&key.canonical())),
            Format::Current(current) => {
                Self::validate_key(key)?;
                if current.blocked(key) {
                    return Err("draft_recovery_required".into());
                }
                Ok(current.drafts.get(&key.canonical()))
            }
        }
    }

    pub fn read(&self, key: &DraftKey) -> Option<&DraftEntry> {
        self.read_checked(key).ok().flatten()
    }

    fn validate_key(key: &DraftKey) -> Result<(), String> {
        if key.surface == "surface:" || DraftKey::parse(&key.canonical()).as_ref() != Some(key) {
            return Err("Некорректная область черновика".into());
        }
        Ok(())
    }

    pub fn save(&mut self, key: DraftKey, value: Value, draft_schema_version: String) -> Result<(), String> {
        if let Some(error) = &self.poisoned {
            return Err(error.clone());
        }
        let entry = DraftEntry {
            value: strip_secrets(value),
            draft_schema_version,
        };
        let mut candidate = self.state.clone();
        match &mut candidate {
            Format::Legacy(legacy) => {
                legacy.drafts.insert(key.canonical(), entry);
            }
            Format::Current(current) => {
                Self::validate_key(&key)?;
                if current.blocked(&key) {
                    return Err("draft_recovery_required".into());
                }
                if current.drafts.get(&key.canonical()) == Some(&entry) {
                    return Ok(());
                }
                current.drafts.insert(key.canonical(), entry);
                current.cleared.remove(&key.canonical());
                current.revision = current.revision.checked_add(1).ok_or("Исчерпана ревизия черновиков")?;
            }
        }
        self.publish(candidate)
    }

    pub fn delete(&mut self, key: &DraftKey) -> Result<bool, String> {
        if let Some(error) = &self.poisoned {
            return Err(error.clone());
        }
        let mut candidate = self.state.clone();
        let removed = match &mut candidate {
            Format::Legacy(legacy) => legacy.drafts.remove(&key.canonical()).is_some(),
            Format::Current(current) => {
                Self::validate_key(key)?;
                if current.blocked(key) {
                    return Err("draft_recovery_required".into());
                }
                let removed = current.drafts.remove(&key.canonical()).is_some();
                if removed {
                    current.cleared.insert(key.canonical());
                    current.revision = current.revision.checked_add(1).ok_or("Исчерпана ревизия черновиков")?;
                }
                removed
            }
        };
        if removed {
            self.publish(candidate)?;
        }
        Ok(removed)
    }

    fn publish(&mut self, candidate: Format) -> Result<(), String> {
        self.publish_with_fence(candidate, |parent| std::fs::File::open(parent)?.sync_all())
    }

    fn publish_with_fence(
        &mut self,
        candidate: Format,
        fence: impl FnOnce(&Path) -> std::io::Result<()>,
    ) -> Result<(), String> {
        self.publish_with_hooks(candidate, || Ok(()), fence)
    }

    fn publish_with_hooks(
        &mut self,
        candidate: Format,
        before_publication: impl FnOnce() -> std::io::Result<()>,
        fence: impl FnOnce(&Path) -> std::io::Result<()>,
    ) -> Result<(), String> {
        if let Some(error) = &self.poisoned {
            return Err(error.clone());
        }
        let bytes = match &candidate {
            Format::Legacy(legacy) => serde_json::to_vec_pretty(legacy),
            Format::Current(current) => {
                current.validate()?;
                serde_json::to_vec_pretty(current)
            }
        }
        .map_err(|_| "Не удалось подготовить черновики")?;
        if bytes.len() as u64 > MAX_BYTES {
            return Err("Файл черновиков слишком большой".into());
        }
        let mut published = false;
        let result = self.replace_checked(&bytes, &mut published, before_publication, fence);
        if let Err(error) = result {
            let observed = read_image(&self.path).map(|image| image_hash(&image));
            if published || observed.as_ref().is_err() || observed.as_ref().ok() != Some(&self.fingerprint) {
                let receipt = serde_json::json!({"code":"draft_publication_unknown","before_sha256":self.fingerprint,"attempted_sha256":sha256(&bytes),"observed_sha256":observed.ok().flatten()});
                self.poisoned = Some(receipt.to_string());
                return Err(self.poisoned.as_ref().unwrap().clone());
            }
            return Err(error);
        }
        self.fingerprint = Some(sha256(&bytes));
        self.state = candidate;
        self.transition_pending = false;
        Ok(())
    }

    fn replace_checked(
        &self,
        bytes: &[u8],
        published: &mut bool,
        before_publication: impl FnOnce() -> std::io::Result<()>,
        fence: impl FnOnce(&Path) -> std::io::Result<()>,
    ) -> Result<(), String> {
        if image_hash(&read_image(&self.path)?) != self.fingerprint {
            return Err("Файл черновиков изменился. Откройте приложение заново".into());
        }
        crate::client_state::validate_atomic_temporary(&self.path)?;
        let parent = self.path.parent().ok_or("Нет каталога черновиков")?;
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let sequence = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let mut random = [0u8; 16];
        ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut random)
            .map_err(|_| "Не удалось подготовить сохранение черновика")?;
        let nonce = random.iter().map(|byte| format!("{byte:02x}")).collect::<String>();
        let temporary = parent.join(format!(".drafts.json.{}.{nonce}.{sequence}.tmp", std::process::id()));
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&temporary)
            .map_err(|_| "Не удалось сохранить черновики")?;
        let metadata = file
            .metadata()
            .map_err(|_| "Не удалось проверить временный файл черновиков")?;
        let owns_temporary = || {
            std::fs::symlink_metadata(&temporary).is_ok_and(|current| {
                current.is_file()
                    && !current.file_type().is_symlink()
                    && current.dev() == metadata.dev()
                    && current.ino() == metadata.ino()
            })
        };
        let result = (|| -> std::io::Result<()> {
            file.write_all(bytes)?;
            file.set_permissions(std::fs::Permissions::from_mode(0o600))?;
            file.sync_all()?;
            if image_hash(&read_image(&self.path).map_err(std::io::Error::other)?) != self.fingerprint
                || !owns_temporary()
            {
                return Err(std::io::Error::other("source_changed"));
            }
            before_publication()?;
            std::fs::rename(&temporary, &self.path)?;
            *published = true;
            fence(parent)
        })();
        drop(file);
        if owns_temporary() {
            let _ = std::fs::remove_file(&temporary);
        }
        result.map_err(|_| "Не удалось подтвердить сохранение черновиков".into())
    }

    #[cfg(test)]
    pub(crate) fn recovery_list(&self, policy_json: &str, policy: &Policy) -> Result<Value, String> {
        let Format::Current(current) = &self.state else {
            return Err("Нужен актуальный состав приложения".into());
        };
        let mut items = Vec::new();
        if let Some(migration) = &current.migration {
            for (id, receipt) in &migration.receipts {
                let target = current.recovery_target(receipt, policy)?;
                let target_sha256 = target
                    .as_ref()
                    .and_then(|target| current.drafts.get(target))
                    .map(digest)
                    .transpose()?;
                items.push(serde_json::json!({"receipt_id":id,"target_key":target,"target_sha256":target_sha256,"sources":receipt.sources,"outcome":receipt.outcome,"reason":receipt.reason,"resolved":current.resolved(id)}));
            }
        }
        Ok(
            serde_json::json!({"schema":"serafima.draft-recovery/1","store_sha256":self.fingerprint.clone().unwrap_or_else(||sha256(&[])),"policy_sha256":sha256(policy_json.as_bytes()),"resource_revision":current.revision,"transition_pending":self.transition_pending,"migration_id":current.migration.as_ref().map(|migration|&migration.id),"items":items}),
        )
    }

    #[cfg(test)]
    pub(crate) fn recovery_show(&self, receipt_id: &str, source_sha256: &str) -> Result<DraftEntry, String> {
        let Format::Current(current) = &self.state else {
            return Err("Нужен актуальный состав приложения".into());
        };
        current
            .migration
            .as_ref()
            .ok_or("Нет архива черновиков")?
            .selected(receipt_id, source_sha256)
    }

    #[cfg(test)]
    pub(crate) fn recover(
        &mut self,
        input: &RecoveryInput,
        policy_json: &str,
        policy: &Policy,
    ) -> Result<RecoveryReceipt, String> {
        if let Some(error) = &self.poisoned {
            return Err(error.clone());
        }
        let Format::Current(current) = &self.state else {
            return Err("Нужен актуальный состав приложения".into());
        };
        let (candidate, receipt) = current.recover(
            input,
            self.fingerprint.as_deref().unwrap_or(&sha256(&[])),
            policy_json,
            policy,
        )?;
        if !current.recovery.contains_key(&input.request_id) {
            self.publish(Format::Current(Box::new(candidate)))?;
        }
        Ok(receipt)
    }
}

fn strip_secrets(value: Value) -> Value {
    match value {
        Value::Object(map) => Value::Object(
            map.into_iter()
                .filter(|(key, _)| key != "credentials" && key != "functions")
                .map(|(key, value)| (key, strip_secrets(value)))
                .collect(),
        ),
        Value::Array(items) => Value::Array(items.into_iter().map(strip_secrets).collect()),
        other => other,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "serafima-ui-drafts-{tag}-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn key() -> DraftKey {
        DraftKey {
            owner: "client:body".to_string(),
            surface: "view:notes".to_string(),
            context_contract: "contract-1".to_string(),
            scope_key: "scope".to_string(),
        }
    }

    #[test]
    fn roundtrip_and_reopen() {
        let dir = temp_dir("roundtrip");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        assert!(drafts.read(&k).is_none());
        drafts
            .save(k.clone(), json!({"text": "черновик"}), "1".to_string())
            .unwrap();
        let reopened = Drafts::open(&dir).unwrap();
        let entry = reopened.read(&k).unwrap();
        assert_eq!(entry.value, json!({"text": "черновик"}));
        assert_eq!(entry.draft_schema_version, "1");
    }

    #[test]
    fn credentials_and_functions_not_saved() {
        let dir = temp_dir("secrets");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        drafts
            .save(
                k.clone(),
                json!({
                    "text": "x",
                    "credentials": {"token": "secret"},
                    "nested": {"functions": ["f"], "keep": true},
                    "functions": ["g"],
                }),
                "1".to_string(),
            )
            .unwrap();
        let entry = Drafts::open(&dir).unwrap().read(&k).unwrap().clone();
        assert_eq!(entry.value, json!({"text": "x", "nested": {"keep": true}}));
        let on_disk = std::fs::read_to_string(dir.join(FILE_NAME)).unwrap();
        assert!(!on_disk.contains("secret"));
        assert!(!on_disk.contains("credentials"));
        assert!(!on_disk.contains("functions"));
    }

    #[test]
    fn incompatible_schema_is_kept_verbatim() {
        let dir = temp_dir("schema");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        drafts
            .save(k.clone(), json!({"legacy": true}), "0-old".to_string())
            .unwrap();

        let entry = Drafts::open(&dir).unwrap().read(&k).unwrap().clone();
        assert_eq!(entry.draft_schema_version, "0-old");
        assert_eq!(entry.value, json!({"legacy": true}));
    }

    #[test]
    fn delete_removes_entry() {
        let dir = temp_dir("delete");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        drafts.save(k.clone(), json!({}), "1".to_string()).unwrap();
        assert!(drafts.delete(&k).unwrap());
        assert!(!drafts.delete(&k).unwrap());
        assert!(Drafts::open(&dir).unwrap().read(&k).is_none());
    }

    #[test]
    fn failed_save_keeps_live_and_cold_value() {
        let dir = temp_dir("save-fault");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        drafts.save(k.clone(), json!({"text":"before"}), "1".into()).unwrap();
        let before = std::fs::read(dir.join(FILE_NAME)).unwrap();
        std::fs::create_dir(dir.join(".drafts.json_tmp")).unwrap();
        assert!(drafts.save(k.clone(), json!({"text":"after"}), "1".into()).is_err());
        assert_eq!(std::fs::read(dir.join(FILE_NAME)).unwrap(), before);
        assert_eq!(drafts.read(&k).unwrap().value, json!({"text":"before"}));
        assert_eq!(
            Drafts::open(&dir).unwrap().read(&k).unwrap().value,
            json!({"text":"before"})
        );
    }

    #[test]
    fn failed_delete_keeps_live_and_cold_value() {
        let dir = temp_dir("delete-fault");
        let k = key();
        let mut drafts = Drafts::open(&dir).unwrap();
        drafts.save(k.clone(), json!({"text":"before"}), "1".into()).unwrap();
        let before = std::fs::read(dir.join(FILE_NAME)).unwrap();
        std::fs::create_dir(dir.join(".drafts.json_tmp")).unwrap();
        assert!(drafts.delete(&k).is_err());
        assert_eq!(std::fs::read(dir.join(FILE_NAME)).unwrap(), before);
        assert_eq!(drafts.read(&k).unwrap().value, json!({"text":"before"}));
        assert_eq!(
            Drafts::open(&dir).unwrap().read(&k).unwrap().value,
            json!({"text":"before"})
        );
    }

    #[test]
    fn publication_fence_fault_poisoned_until_cold_reconciliation() {
        for delete in [false, true] {
            let dir = temp_dir("publication-fence");
            let k = key();
            let mut drafts = Drafts::open(&dir).unwrap();
            drafts.save(k.clone(), json!({"text":"before"}), "1".into()).unwrap();
            let before = std::fs::read(dir.join(FILE_NAME)).unwrap();
            let mut candidate = drafts.state.clone();
            let Format::Legacy(legacy) = &mut candidate else {
                panic!("legacy");
            };
            if delete {
                legacy.drafts.remove(&k.canonical());
            } else {
                legacy.drafts.insert(
                    k.canonical(),
                    DraftEntry {
                        value: json!({"text":"after"}),
                        draft_schema_version: "1".into(),
                    },
                );
            }
            let attempted = serde_json::to_vec_pretty(legacy).unwrap();
            let moved = dir.with_extension("moved");
            let error = drafts
                .publish_with_fence(candidate, |parent| {
                    std::fs::rename(parent, &moved)?;
                    std::fs::File::open(parent)?.sync_all()
                })
                .unwrap_err();
            let receipt: Value = serde_json::from_str(&error).unwrap();
            assert_eq!(receipt["code"], "draft_publication_unknown");
            assert_eq!(receipt["before_sha256"], sha256(&before));
            assert_eq!(receipt["attempted_sha256"], sha256(&attempted));
            assert!(drafts.read_checked(&k).is_err());
            assert_eq!(
                drafts.save(k.clone(), json!({"text":"retry"}), "1".into()).unwrap_err(),
                error
            );
            assert_eq!(drafts.delete(&k).unwrap_err(), error);
            let cold_bytes = std::fs::read(moved.join(FILE_NAME)).unwrap();
            assert!(cold_bytes == before || cold_bytes == attempted);
            assert_eq!(cold_bytes, attempted);
            let cold = Drafts::open(&moved).unwrap();
            if delete {
                assert!(cold.read_checked(&k).unwrap().is_none());
            } else {
                assert_eq!(cold.read_checked(&k).unwrap().unwrap().value, json!({"text":"after"}));
            }
            std::fs::remove_dir_all(moved).unwrap();
        }
    }

    fn crash_policy() -> (Binding, String, Policy) {
        let raw=json!({"schema":"serafima.draft-policy/1","cohort":"surface-identity.v2","min_native_version":"0.1.1","client_profile_sha256":"a".repeat(64),"modules":[{"module_id":"assistant-ui","version":"0.1.3"}],"rules":[{"owner":{"source":"client","instance_id":"body"},"context_contract":"contract-1","legacy_surface":"","surface":"notes","scope_prefix":null,"scope_exact":"scope"}],"cross_context":[]}).to_string();
        let policy: Policy = serde_json::from_str(&raw).unwrap();
        policy.validate().unwrap();
        (
            Binding {
                server_id: "crash-fixture".into(),
                certificate_pin: "A".repeat(64),
                profile_id: "crash-fixture".into(),
            },
            raw,
            policy,
        )
    }

    fn crash_publication_child() {
        let root = std::env::var_os("R6_SYNTHETIC_CRASH_ROOT").expect("synthetic root");
        let dir = PathBuf::from(root);
        assert_eq!(
            std::fs::read(dir.join("synthetic-marker")).unwrap(),
            b"R6 synthetic crash fixture"
        );
        let _lease = crate::client_state::DirLock::acquire(&dir).unwrap();
        let (binding, raw, policy) = crash_policy();
        let mut store = Drafts::prepare_cohort(&dir, binding, &raw, &policy).unwrap();
        let phase = std::env::var("R6_SYNTHETIC_CRASH_PHASE").unwrap();
        store
            .publish_with_hooks(
                store.state.clone(),
                || {
                    if phase == "before" {
                        unsafe { libc::_exit(73) }
                    }
                    Ok(())
                },
                |parent| {
                    if phase == "after" {
                        unsafe { libc::_exit(73) }
                    }
                    std::fs::File::open(parent)?.sync_all()
                },
            )
            .unwrap();
        panic!("child did not crash");
    }

    #[test]
    fn abrupt_process_loss_before_and_after_rename_reopens_one_complete_transition() {
        if std::env::var_os("R6_SYNTHETIC_CRASH_ROOT").is_some() {
            crash_publication_child();
        }
        for phase in ["before", "after"] {
            let dir = temp_dir("crash");
            std::fs::write(dir.join("synthetic-marker"), b"R6 synthetic crash fixture").unwrap();
            let mut old = key();
            old.surface = "surface:".into();
            let mut legacy = Drafts::open(&dir).unwrap();
            legacy
                .save(old, json!({"text":"exact\ncrash bytes"}), "old-schema".into())
                .unwrap();
            let before = std::fs::read(dir.join(FILE_NAME)).unwrap();
            drop(legacy);
            let name = format!(
                "{}::abrupt_process_loss_before_and_after_rename_reopens_one_complete_transition",
                module_path!()
            );
            let name = name.split_once("::").unwrap().1;
            let status = std::process::Command::new(std::env::current_exe().unwrap())
                .args(["--exact", name, "--nocapture"])
                .env("R6_SYNTHETIC_CRASH_ROOT", &dir)
                .env("R6_SYNTHETIC_CRASH_PHASE", phase)
                .status()
                .unwrap();
            assert_eq!(status.code(), Some(73));
            let _lease = crate::client_state::DirLock::acquire(&dir).unwrap();
            if phase == "before" {
                assert_eq!(std::fs::read(dir.join(FILE_NAME)).unwrap(), before);
            } else {
                let state: State = serde_json::from_slice(&std::fs::read(dir.join(FILE_NAME)).unwrap()).unwrap();
                state.validate().unwrap();
                assert_eq!(state.migration.unwrap().source_sha256, sha256(&before));
            }
            let (binding, raw, policy) = crash_policy();
            let mut current = Drafts::prepare_cohort(&dir, binding.clone(), &raw, &policy).unwrap();
            current.commit_transition().unwrap();
            let stable = std::fs::read(dir.join(FILE_NAME)).unwrap();
            let mut target = key();
            target.surface = "surface:notes".into();
            assert_eq!(
                current.read_checked(&target).unwrap().unwrap().value,
                json!({"text":"exact\ncrash bytes"})
            );
            drop(current);
            let mut reopened = Drafts::prepare_cohort(&dir, binding, &raw, &policy).unwrap();
            reopened.commit_transition().unwrap();
            assert_eq!(std::fs::read(dir.join(FILE_NAME)).unwrap(), stable);
            assert!(reopened.delete(&target).unwrap());
            std::fs::remove_dir_all(&dir).unwrap();
        }
    }
}

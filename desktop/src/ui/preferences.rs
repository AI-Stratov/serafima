use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::draft_policy::{Binding, sha256, strict_json};

pub const FILE_NAME: &str = "preferences.json";
const MAX_BYTES: u64 = 8 * 1024 * 1024;
const MAX_VALUE_BYTES: usize = 64 * 1024;
const MAX_ENTRIES: usize = 256;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PreferenceKey {
    pub owner: String,
    pub surface: String,
    pub namespace: String,
}

impl PreferenceKey {
    fn validate(&self) -> Result<(), String> {
        if self.owner.is_empty()
            || self.owner.len() > 512
            || self.owner.chars().any(char::is_control)
            || !self.surface.starts_with("surface:")
            || self.surface.len() <= "surface:".len()
            || self.surface.len() > 256
            || self.surface.chars().any(char::is_control)
            || self.namespace.is_empty()
            || self.namespace.len() > 96
            || !self
                .namespace
                .bytes()
                .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || b"._-".contains(&byte))
        {
            return Err("Некорректная область настройки интерфейса".into());
        }
        Ok(())
    }

    fn canonical(&self) -> Result<String, String> {
        self.validate()?;
        serde_json::to_string(self).map_err(|_| "Не удалось определить область настройки".into())
    }
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct State {
    version: u8,
    binding: Binding,
    values: BTreeMap<String, Value>,
}

fn decode(bytes: &[u8]) -> Result<State, String> {
    let state: State = serde_json::from_value(strict_json(bytes)?).map_err(|_| "Файл настроек интерфейса повреждён")?;
    state.binding.validate()?;
    if state.version != 1 || state.values.len() > MAX_ENTRIES {
        return Err("Версия или объём настроек интерфейса не поддерживаются".into());
    }
    for (key, value) in &state.values {
        let parsed: PreferenceKey = serde_json::from_str(key).map_err(|_| "Область настройки повреждена")?;
        if parsed.canonical()? != *key
            || serde_json::to_vec(value).map_err(|_| "Настройка повреждена")?.len() > MAX_VALUE_BYTES
        {
            return Err("Настройка интерфейса повреждена".into());
        }
    }
    Ok(state)
}

fn image(path: &Path) -> Result<Option<crate::client_state::StateImage>, String> {
    crate::client_state::read_state_file(path, MAX_BYTES)
}

fn fingerprint(path: &Path) -> Result<Option<String>, String> {
    Ok(image(path)?.map(|value| sha256(&value.bytes)))
}

pub struct Preferences {
    path: PathBuf,
    state: State,
    fingerprint: Option<String>,
    poisoned: bool,
}

impl Preferences {
    pub fn validate_readonly(data_dir: &Path) -> Result<(), String> {
        let path = data_dir.join(FILE_NAME);
        crate::client_state::validate_atomic_temporary(&path)?;
        if let Some(value) = image(&path)? {
            decode(&value.bytes)?;
        }
        Ok(())
    }

    pub fn open(data_dir: &Path, binding: Binding) -> Result<Self, String> {
        binding.validate()?;
        Self::validate_readonly(data_dir)?;
        let path = data_dir.join(FILE_NAME);
        let current = image(&path)?;
        let state = match &current {
            Some(value) => {
                let saved = decode(&value.bytes)?;
                if saved.binding != binding {
                    return Err("Настройки интерфейса относятся к другому подключению".into());
                }
                saved
            }
            None => State {
                version: 1,
                binding,
                values: BTreeMap::new(),
            },
        };
        Ok(Self {
            path,
            state,
            fingerprint: current.map(|value| sha256(&value.bytes)),
            poisoned: false,
        })
    }

    pub fn read(&self, key: &PreferenceKey) -> Result<Option<Value>, String> {
        if self.poisoned {
            return Err("preference_publication_unknown".into());
        }
        Ok(self.state.values.get(&key.canonical()?).cloned())
    }

    pub fn save(&mut self, key: PreferenceKey, value: Value) -> Result<(), String> {
        if self.poisoned {
            return Err("preference_publication_unknown".into());
        }
        let key = key.canonical()?;
        if serde_json::to_vec(&value)
            .map_err(|_| "Не удалось подготовить настройку")?
            .len()
            > MAX_VALUE_BYTES
        {
            return Err("Настройка интерфейса слишком большая".into());
        }
        if self.state.values.get(&key) == Some(&value) {
            return Ok(());
        }
        let mut candidate = self.state.clone();
        candidate.values.insert(key, value);
        if candidate.values.len() > MAX_ENTRIES {
            return Err("Достигнут предел настроек интерфейса".into());
        }
        let bytes = serde_json::to_vec(&candidate).map_err(|_| "Не удалось подготовить настройки")?;
        if bytes.len() as u64 > MAX_BYTES {
            return Err("Файл настроек интерфейса слишком большой".into());
        }
        if fingerprint(&self.path)? != self.fingerprint {
            return Err("Настройки интерфейса изменились. Откройте приложение заново".into());
        }
        if let Err(error) = crate::client_state::atomic_write(&self.path, &bytes) {
            if fingerprint(&self.path).ok().as_ref() != Some(&self.fingerprint) {
                self.poisoned = true;
                return Err("preference_publication_unknown".into());
            }
            return Err(format!("Не удалось сохранить настройки интерфейса: {error}"));
        }
        self.fingerprint = Some(sha256(&bytes));
        self.state = candidate;
        Ok(())
    }
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    struct Fixture(PathBuf);
    impl Fixture {
        fn new() -> Self {
            static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
            let sequence = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
            let path = std::env::temp_dir().join(format!("serafima-preferences-{}-{sequence}", std::process::id()));
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }
    }
    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
    fn binding() -> Binding {
        Binding {
            server_id: "primary".into(),
            certificate_pin: "A".repeat(64),
            profile_id: "work".into(),
        }
    }
    fn key() -> PreferenceKey {
        PreferenceKey {
            owner: "client:workspace_ui".into(),
            surface: "surface:workspace".into(),
            namespace: "shell.navigation.v1".into(),
        }
    }

    #[test]
    fn preferences_survive_reopen_and_draft_cleanup_but_refuse_other_profile() {
        let fixture = Fixture::new();
        let _lease = crate::client_state::DirLock::acquire(&fixture.0).unwrap();
        let mut store = Preferences::open(&fixture.0, binding()).unwrap();
        store
            .save(key(), serde_json::json!({"pinned_keys":["plugin-a"]}))
            .unwrap();
        std::fs::write(fixture.0.join("drafts.json"), b"temporary").unwrap();
        std::fs::remove_file(fixture.0.join("drafts.json")).unwrap();
        drop(store);
        let reopened = Preferences::open(&fixture.0, binding()).unwrap();
        assert_eq!(
            reopened.read(&key()).unwrap(),
            Some(serde_json::json!({"pinned_keys":["plugin-a"]}))
        );
        let mut foreign = binding();
        foreign.profile_id = "personal".into();
        assert!(Preferences::open(&fixture.0, foreign).is_err());
    }

    #[test]
    fn failed_atomic_save_keeps_prior_memory_and_bytes() {
        let fixture = Fixture::new();
        let _lease = crate::client_state::DirLock::acquire(&fixture.0).unwrap();
        let mut store = Preferences::open(&fixture.0, binding()).unwrap();
        store.save(key(), serde_json::json!({"pinned_keys":["a"]})).unwrap();
        let before = std::fs::read(fixture.0.join(FILE_NAME)).unwrap();
        let foreign = fixture.0.join("foreign");
        std::fs::write(&foreign, b"foreign").unwrap();
        symlink(&foreign, fixture.0.join(".preferences.json_tmp")).unwrap();
        assert!(store.save(key(), serde_json::json!({"pinned_keys":["b"]})).is_err());
        assert_eq!(
            store.read(&key()).unwrap(),
            Some(serde_json::json!({"pinned_keys":["a"]}))
        );
        assert_eq!(std::fs::read(fixture.0.join(FILE_NAME)).unwrap(), before);
        assert_eq!(std::fs::read(foreign).unwrap(), b"foreign");
    }

    #[test]
    fn preference_keys_are_scoped_and_namespace_is_bounded() {
        let fixture = Fixture::new();
        let _lease = crate::client_state::DirLock::acquire(&fixture.0).unwrap();
        let mut store = Preferences::open(&fixture.0, binding()).unwrap();
        store.save(key(), Value::Bool(true)).unwrap();
        let mut other = key();
        other.owner = "client:another".into();
        assert_eq!(store.read(&other).unwrap(), None);
        let mut bad = key();
        bad.namespace = "../foreign".into();
        assert!(store.save(bad, Value::Null).is_err());
        assert!(store.save(key(), Value::String("x".repeat(MAX_VALUE_BYTES))).is_err());
    }
}

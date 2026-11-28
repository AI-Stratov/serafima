use std::collections::HashSet;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::client_state::atomic_write;

pub use crate::client_state::DirLock;

use super::wire::{self, Mutation};

pub const OUTBOX_FILE: &str = "text-outbox.json";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CommandState {
    Pending,
    Confirmed,
    Blocked,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Command {
    pub local_id: String,
    pub local_seq: u64,
    pub server_id: String,
    pub mutation: Mutation,
    pub intent_sha256: String,
    #[serde(default, skip_serializing_if = "not_keyed")]
    pub keyed: bool,
    pub state: CommandState,
    pub receipt: Option<Value>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct OutboxFile {
    version: u8,
    last_local_seq: u64,
    commands: Vec<Command>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    discarded: Vec<DiscardedIntent>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    owner: Option<ProviderOwner>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct DiscardedIntent {
    server_id: String,
    conversation_id: String,
    input_id: String,
    intent_sha256: String,
}

fn not_keyed(value: &bool) -> bool {
    !value
}

fn intent_hash(server_id: &str, mutation: &Mutation, keyed: bool) -> String {
    if !keyed {
        return wire::intent_sha256(server_id, mutation);
    }
    let value = serde_json::json!({"server_id":server_id,"mutation":mutation,"keyed":true});
    ring::digest::digest(&ring::digest::SHA256, &wire::canonical_json(&value))
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ProviderOwner {
    server_id: String,
    certificate_pin: String,
    provider_instance_id: String,
}

fn canonical_pin(pin: &str) -> String {
    pin.chars()
        .filter(char::is_ascii_hexdigit)
        .collect::<String>()
        .to_ascii_uppercase()
}

fn validate_owner(owner: &ProviderOwner) -> Result<(), String> {
    let provider = &owner.provider_instance_id;
    if owner.server_id.trim().is_empty()
        || owner.certificate_pin.len() != 64
        || !owner
            .certificate_pin
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'A'..=b'F').contains(&byte))
        || provider.is_empty()
        || provider.len() > 64
        || !provider.as_bytes()[0].is_ascii_alphanumeric()
        || !provider
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-' || byte == b'_')
    {
        return Err("Некорректный владелец сохранённых сообщений".into());
    }
    Ok(())
}

pub use crate::client_state::DirLock as _DirLockAlias;

pub struct Store {
    path: PathBuf,
    outbox: OutboxFile,
    provider_required: bool,
    owner_persisted: bool,

    _lock: Option<DirLock>,
}

fn load_outbox(data_dir: &Path) -> Result<(PathBuf, OutboxFile), String> {
    let path = data_dir.join(OUTBOX_FILE);
    let outbox = match crate::client_state::read_state_file(&path, 256 * 1024 * 1024)? {
        None => OutboxFile {
            version: 1,
            last_local_seq: 0,
            commands: Vec::new(),
            discarded: Vec::new(),
            owner: None,
        },
        Some(image) => {
            let file: OutboxFile =
                serde_json::from_slice(&image.bytes).map_err(|_| "Сохранённые сообщения повреждены")?;
            validate(&file)?;
            file
        }
    };
    Ok((path, outbox))
}

impl Store {
    pub(crate) fn validate_endpoint(&self, server_id: &str, pin: &str) -> Result<(), String> {
        if !self.matches_endpoint(server_id, pin)
            || self
                .outbox
                .commands
                .iter()
                .any(|command| command.server_id != server_id)
        {
            return Err("Сохранённые сообщения относятся к другому серверу".into());
        }
        Ok(())
    }

    pub fn open(data_dir: &Path) -> Result<Store, String> {
        let lock = DirLock::acquire(data_dir)?;
        let (path, outbox) = load_outbox(data_dir)?;
        crate::client_state::validate_atomic_temporary(&path)?;
        Ok(Store {
            path,
            provider_required: outbox.owner.is_some(),
            owner_persisted: outbox.owner.is_some(),
            outbox,
            _lock: Some(lock),
        })
    }

    pub fn open_with_lease(data_dir: &Path, lease: &DirLock) -> Result<Store, String> {
        if lease.path().parent() != Some(data_dir) {
            return Err(format!("lease от другого root: {}", lease.path().display()));
        }
        let (path, outbox) = load_outbox(data_dir)?;
        crate::client_state::validate_atomic_temporary(&path)?;
        Ok(Store {
            path,
            provider_required: outbox.owner.is_some(),
            owner_persisted: outbox.owner.is_some(),
            outbox,
            _lock: None,
        })
    }

    pub fn commands(&self) -> &[Command] {
        &self.outbox.commands
    }

    pub(super) fn provider(&self) -> Option<&str> {
        self.outbox
            .owner
            .as_ref()
            .map(|owner| owner.provider_instance_id.as_str())
    }

    pub(super) fn require_provider(&mut self) {
        self.provider_required = true;
    }

    pub(super) fn requires_provider(&self) -> bool {
        self.provider_required
    }

    pub(super) fn matches_endpoint(&self, server_id: &str, pin: &str) -> bool {
        self.outbox
            .owner
            .as_ref()
            .is_none_or(|owner| owner.server_id == server_id && owner.certificate_pin == canonical_pin(pin))
    }

    pub(super) fn bind_provider(&mut self, server_id: &str, pin: &str, provider: &str) -> Result<(), String> {
        self.provider_required = true;
        let owner = ProviderOwner {
            server_id: server_id.to_string(),
            certificate_pin: canonical_pin(pin),
            provider_instance_id: provider.to_string(),
        };
        validate_owner(&owner)?;
        if let Some(bound) = &self.outbox.owner {
            if bound != &owner {
                return Err("Подключение относится к другому ассистенту".into());
            }
            if self.owner_persisted {
                return Ok(());
            }
        } else {
            if self
                .outbox
                .commands
                .iter()
                .any(|command| command.server_id != server_id)
            {
                return Err("Сохранённые сообщения относятся к другому серверу".into());
            }
            self.outbox.owner = Some(owner);
            self.outbox.version = 2;
        }
        self.persist()?;
        self.owner_persisted = true;
        Ok(())
    }

    pub(super) fn data_dir(&self) -> &Path {
        self.path.parent().unwrap()
    }

    pub fn read_snapshot(data_dir: &Path) -> Result<Vec<Command>, String> {
        let path = data_dir.join(OUTBOX_FILE);
        match std::fs::read(&path) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Vec::new()),
            raw => {
                let bytes = raw.map_err(|e| format!("{}: {e}", path.display()))?;
                let file: OutboxFile =
                    serde_json::from_slice(&bytes).map_err(|e| format!("{} не разбирается: {e}", path.display()))?;
                validate(&file).map_err(|e| format!("{}: {e}", path.display()))?;
                Ok(file.commands)
            }
        }
    }

    pub fn last_local_seq(&self) -> u64 {
        self.outbox.last_local_seq
    }

    pub fn append(&mut self, server_id: &str, mutation: Mutation) -> Result<Command, String> {
        self.append_command(server_id, mutation, false)
    }

    fn append_command(&mut self, server_id: &str, mutation: Mutation, keyed: bool) -> Result<Command, String> {
        if self
            .outbox
            .owner
            .as_ref()
            .is_some_and(|owner| owner.server_id != server_id)
        {
            return Err("Сохранённые сообщения относятся к другому серверу".into());
        }
        mutation.validate().map_err(|e| format!("mutation: {e}"))?;
        if keyed && (!self.owner_persisted || self.outbox.owner.is_none()) {
            return Err("Подключение ещё не подтвердило владельца сообщений".into());
        }
        let old_version = self.outbox.version;
        if keyed {
            self.outbox.version = 3;
        }
        let local_seq = self.outbox.last_local_seq + 1;
        let command = Command {
            local_id: format!("local-{local_seq}"),
            local_seq,
            server_id: server_id.to_string(),
            intent_sha256: intent_hash(server_id, &mutation, keyed),
            keyed,
            mutation,
            state: CommandState::Pending,
            receipt: None,
            error: None,
        };
        self.outbox.commands.push(command.clone());
        self.outbox.last_local_seq = local_seq;
        if let Err(e) = self.persist() {
            self.outbox.commands.pop();
            self.outbox.last_local_seq = local_seq - 1;
            self.outbox.version = old_version;
            return Err(e);
        }
        Ok(command)
    }

    pub fn keyed_input_id(
        &self,
        server_id: &str,
        fingerprint: &str,
        conversation_id: &str,
        operation_key: &str,
    ) -> Result<String, String> {
        if operation_key.is_empty() || operation_key.len() > 128 || operation_key.chars().any(char::is_control) {
            return Err("Некорректный ключ отправки".into());
        }
        let owner = self
            .outbox
            .owner
            .as_ref()
            .ok_or("Подключение ещё не подтвердило владельца сообщений")?;
        if !self.owner_persisted {
            return Err("Подключение ещё не сохранило владельца сообщений".into());
        }
        if owner.server_id != server_id || owner.certificate_pin != canonical_pin(fingerprint) {
            return Err("Ключ отправки относится к другому подключению".into());
        }
        let value = serde_json::json!({"owner":owner,"conversation_id":conversation_id,"operation_key":operation_key});
        let digest = ring::digest::digest(&ring::digest::SHA256, &wire::canonical_json(&value));
        Ok(format!(
            "in-key-{}",
            digest
                .as_ref()
                .iter()
                .map(|byte| format!("{byte:02x}"))
                .collect::<String>()
        ))
    }

    pub fn append_reused(&mut self, server_id: &str, mutation: Mutation) -> Result<Command, String> {
        if let Mutation::Submit {
            conversation_id,
            input_id,
            ..
        } = &mutation
        {
            if let Some(discarded) = self
                .outbox
                .discarded
                .iter()
                .find(|discarded| &discarded.conversation_id == conversation_id && &discarded.input_id == input_id)
            {
                return Err(if discarded.server_id == server_id
                    && discarded.intent_sha256 == intent_hash(server_id, &mutation, true)
                {
                    "input_discarded"
                } else {
                    "input_id_conflict"
                }
                .into());
            }
            if let Some(command) = self.outbox.commands.iter().find(|command| {
                matches!(&command.mutation, Mutation::Submit {conversation_id: saved_conversation, input_id: saved_input, ..} if saved_conversation == conversation_id && saved_input == input_id)
            }) {
                if command.server_id != server_id || command.mutation != mutation {
                    return Err("input_id_conflict".into());
                }
                return Ok(command.clone());
            }
        } else {
            return Err("Нужна отправка сообщения с устойчивым ключом".into());
        }
        self.append_command(server_id, mutation, true)
    }

    pub fn confirm(&mut self, local_id: &str, receipt: Value) -> Result<(), String> {
        let position = self.position(local_id)?;
        let command = &self.outbox.commands[position];
        if command.state != CommandState::Pending {
            return Err(format!(
                "{local_id} в состоянии {:?}, подтверждение принимает только pending",
                command.state
            ));
        }
        check_receipt(&command.mutation, &receipt)?;
        let previous = (command.state, command.receipt.clone(), command.error.clone());
        let command = &mut self.outbox.commands[position];
        command.state = CommandState::Confirmed;
        command.receipt = Some(receipt);
        command.error = None;
        if let Err(e) = self.persist() {
            let (state, receipt, error) = previous;
            let command = &mut self.outbox.commands[position];
            command.state = state;
            command.receipt = receipt;
            command.error = error;
            return Err(e);
        }
        Ok(())
    }

    pub fn block(&mut self, local_id: &str, error: &str) -> Result<(), String> {
        if error.trim().is_empty() {
            return Err("blocked требует error".into());
        }
        let position = self.position(local_id)?;
        let command = &self.outbox.commands[position];
        if command.state != CommandState::Pending {
            return Err(format!(
                "{local_id} в состоянии {:?}, блокируется только pending",
                command.state
            ));
        }
        let previous = (command.state, command.receipt.clone(), command.error.clone());
        let command = &mut self.outbox.commands[position];
        command.state = CommandState::Blocked;
        command.receipt = None;
        command.error = Some(error.to_string());
        if let Err(e) = self.persist() {
            let (state, receipt, old_error) = previous;
            let command = &mut self.outbox.commands[position];
            command.state = state;
            command.receipt = receipt;
            command.error = old_error;
            return Err(e);
        }
        Ok(())
    }

    fn position(&self, local_id: &str) -> Result<usize, String> {
        self.outbox
            .commands
            .iter()
            .position(|command| command.local_id == local_id)
            .ok_or_else(|| format!("нет команды {local_id}"))
    }

    pub fn retry(&mut self, local_id: &str) -> Result<(), String> {
        let position = self.position(local_id)?;
        if self.outbox.commands[position].state != CommandState::Blocked {
            return Err(format!(
                "{local_id} в состоянии {:?}, retry принимает только blocked",
                self.outbox.commands[position].state
            ));
        }
        let command = &mut self.outbox.commands[position];
        command.state = CommandState::Pending;
        if let Err(e) = self.persist() {
            let command = &mut self.outbox.commands[position];
            command.state = CommandState::Blocked;
            return Err(e);
        }
        Ok(())
    }

    pub fn discard(&mut self, local_id: &str) -> Result<(), String> {
        let position = self.position(local_id)?;
        let state = self.outbox.commands[position].state;
        if state != CommandState::Pending && state != CommandState::Blocked {
            return Err(format!(
                "{local_id} в состоянии {state:?}, discard принимает только pending и blocked"
            ));
        }
        let command = self.outbox.commands.remove(position);
        if command.keyed {
            let Mutation::Submit {
                conversation_id,
                input_id,
                ..
            } = &command.mutation
            else {
                self.outbox.commands.insert(position, command);
                return Err("Устойчивый ключ относится не к отправке сообщения".into());
            };
            self.outbox.discarded.push(DiscardedIntent {
                server_id: command.server_id.clone(),
                conversation_id: conversation_id.clone(),
                input_id: input_id.clone(),
                intent_sha256: command.intent_sha256.clone(),
            });
        }
        if let Err(e) = self.persist() {
            if command.keyed {
                self.outbox.discarded.pop();
            }
            self.outbox.commands.insert(position, command);
            return Err(e);
        }
        Ok(())
    }

    pub fn remove_terminal(&mut self, local_id: &str, entry: &wire::EntryView) -> Result<(), String> {
        if !entry.state.is_terminal() {
            return Err(format!("entry в состоянии {:?} не terminal", entry.state));
        }
        let position = self.position(local_id)?;
        let command = &self.outbox.commands[position];
        if command.state != CommandState::Confirmed {
            return Err(format!(
                "{local_id} в состоянии {:?}, terminal-удаление принимает только confirmed",
                command.state
            ));
        }
        let receipt = command.receipt.as_ref().expect("confirmed с receipt");
        let receipt_turn_id = receipt
            .get("turn_id")
            .and_then(Value::as_str)
            .ok_or_else(|| "receipt.turn_id: строка".to_string())?;
        if entry.turn_id != receipt_turn_id {
            return Err(format!("entry.turn_id {} не совпадает с receipt", entry.turn_id));
        }
        let conversation_id = match &command.mutation {
            Mutation::Submit {
                conversation_id,
                input_id,
                ..
            } => {
                if entry.source_id != *input_id {
                    return Err("entry trigger input_id не совпадает с mutation".into());
                }
                conversation_id
            }
            Mutation::Cancel {
                conversation_id,
                turn_id,
            } => {
                if entry.turn_id != *turn_id {
                    return Err("entry.turn_id не совпадает с целью cancel".into());
                }
                conversation_id
            }
            _ => return Err("terminal-удаление принимает только submit/cancel".into()),
        };
        if &entry.conversation_id != conversation_id {
            return Err("entry.conversation_id не совпадает с mutation".into());
        }
        let command = self.outbox.commands.remove(position);
        if let Err(e) = self.persist() {
            self.outbox.commands.insert(position, command);
            return Err(e);
        }
        Ok(())
    }

    fn persist(&self) -> Result<(), String> {
        let bytes = serde_json::to_vec(&self.outbox).map_err(|e| format!("outbox не сериализуется: {e}"))?;
        if bytes.len() as u64 > 256 * 1024 * 1024 {
            return Err("Хранилище отправок достигло поддерживаемого предела".into());
        }
        atomic_write(&self.path, &bytes).map_err(|e| format!("{}: {e}", self.path.display()))
    }
}

fn validate(file: &OutboxFile) -> Result<(), String> {
    if !matches!(file.version, 1..=3)
        || (file.version >= 2) != file.owner.is_some()
        || (file.version < 3 && (!file.discarded.is_empty() || file.commands.iter().any(|command| command.keyed)))
    {
        return Err(format!("неизвестная версия outbox {}", file.version));
    }
    if let Some(owner) = &file.owner {
        validate_owner(owner)?;
    }
    let mut seen = HashSet::new();
    let mut prev = 0u64;
    let mut max_seq = 0u64;
    let mut inputs = HashSet::new();
    for command in file.commands.iter() {
        if file
            .owner
            .as_ref()
            .is_some_and(|owner| owner.server_id != command.server_id)
        {
            return Err("Сообщение относится к другому серверу".into());
        }
        if command.local_seq <= prev {
            return Err(format!("local_seq {} не строго возрастает", command.local_seq));
        }
        prev = command.local_seq;
        max_seq = max_seq.max(command.local_seq);
        if !seen.insert(&command.local_id) {
            return Err(format!("local_id {} повторяется", command.local_id));
        }
        if command.server_id.trim().is_empty() {
            return Err(format!("{}: пустой server_id", command.local_id));
        }
        command
            .mutation
            .validate()
            .map_err(|e| format!("{}: {e}", command.local_id))?;
        let intent = intent_hash(&command.server_id, &command.mutation, command.keyed);
        if command.intent_sha256 != intent {
            return Err(format!("{}: hash intent не совпал", command.local_id));
        }
        if command.keyed {
            let Mutation::Submit {
                conversation_id,
                input_id,
                ..
            } = &command.mutation
            else {
                return Err("Устойчивый ключ относится не к отправке сообщения".into());
            };
            if !inputs.insert((command.server_id.clone(), conversation_id.clone(), input_id.clone())) {
                return Err("Устойчивый ключ отправки повторяется".into());
            }
        }
        match command.state {
            CommandState::Pending => {
                if command.receipt.is_some() {
                    return Err(format!("{}: pending с receipt", command.local_id));
                }
            }
            CommandState::Confirmed => {
                let receipt = command
                    .receipt
                    .as_ref()
                    .ok_or_else(|| format!("{}: confirmed без receipt", command.local_id))?;
                check_receipt(&command.mutation, receipt).map_err(|e| format!("{}: {e}", command.local_id))?;
                if command.error.is_some() {
                    return Err(format!("{}: confirmed с error", command.local_id));
                }
            }
            CommandState::Blocked => {
                if command.receipt.is_some() {
                    return Err(format!("{}: blocked с receipt", command.local_id));
                }
                if command.error.as_deref().map(str::trim).unwrap_or("").is_empty() {
                    return Err(format!("{}: blocked без error", command.local_id));
                }
            }
        }
    }
    for discarded in &file.discarded {
        if file
            .owner
            .as_ref()
            .is_none_or(|owner| owner.server_id != discarded.server_id)
            || discarded.conversation_id.trim().is_empty()
            || discarded.input_id.trim().is_empty()
            || discarded.intent_sha256.len() != 64
            || !discarded
                .intent_sha256
                .bytes()
                .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
            || !inputs.insert((
                discarded.server_id.clone(),
                discarded.conversation_id.clone(),
                discarded.input_id.clone(),
            ))
        {
            return Err("Подтверждение отмены отправки повреждено".into());
        }
    }
    if file.last_local_seq < max_seq {
        return Err(format!(
            "last_local_seq {} меньше максимального local_seq {max_seq}",
            file.last_local_seq
        ));
    }
    Ok(())
}

fn check_receipt(mutation: &Mutation, receipt: &Value) -> Result<(), String> {
    let object = receipt.as_object().ok_or_else(|| "receipt не объект".to_string())?;
    let field = |name: &str| {
        object
            .get(name)
            .and_then(Value::as_str)
            .filter(|s| !s.trim().is_empty())
    };
    let matches = match mutation {
        Mutation::Submit {
            conversation_id,
            input_id,
            model_ref,
            ..
        } => {
            field("conversation_id") == Some(conversation_id.as_str())
                && field("input_id") == Some(input_id.as_str())
                && model_ref
                    .as_ref()
                    .is_none_or(|choice| object.get("model_ref") == serde_json::to_value(choice).ok().as_ref())
        }
        Mutation::Cancel {
            conversation_id,
            turn_id,
        } => field("conversation_id") == Some(conversation_id.as_str()) && field("turn_id") == Some(turn_id.as_str()),
        _ => return Err("receipt подтверждает только submit/cancel".into()),
    };
    if matches {
        Ok(())
    } else {
        Err("receipt не коррелирует с mutation".into())
    }
}

#[cfg(test)]
mod owner_tests {
    use super::*;
    use serde_json::json;

    fn root(tag: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "text-owner-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ))
    }

    #[test]
    fn keyed_model_submit_survives_reopen_and_refuses_changed_payload_or_receipt() {
        let root = root("keyed-model");
        let pin = "ab".repeat(32);
        let mut store = Store::open(&root).unwrap();
        store.bind_provider("server", &pin, "assistant").unwrap();
        let input_id = store.keyed_input_id("server", &pin, "main", "send-1").unwrap();
        let mutation = Mutation::Submit {
            conversation_id: "main".into(),
            input_id: input_id.clone(),
            text: "saved draft".into(),
            mode: wire::Mode::Queued,
            target_turn_id: None,
            model_ref: Some(wire::ModelRef {
                model_id: "x".into(),
                catalog_revision: "catalog-1".into(),
            }),
        };
        let first = store.append_reused("server", mutation.clone()).unwrap();
        let bytes = std::fs::read(root.join(OUTBOX_FILE)).unwrap();
        drop(store);
        let mut store = Store::open(&root).unwrap();
        assert_eq!(
            store.keyed_input_id("server", &pin, "main", "send-1").unwrap(),
            input_id
        );
        assert_ne!(
            store.keyed_input_id("server", &pin, "other", "send-1").unwrap(),
            input_id
        );
        assert!(
            store
                .keyed_input_id("server", &"cd".repeat(32), "main", "send-1")
                .is_err()
        );
        assert_eq!(store.append_reused("server", mutation.clone()).unwrap(), first);
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), bytes);
        let mut changed = mutation;
        if let Mutation::Submit { model_ref, .. } = &mut changed {
            model_ref.as_mut().unwrap().model_id = "y".into();
        }
        assert!(store.append_reused("server", changed).is_err());
        assert!(store.confirm(&first.local_id, json!({"conversation_id":"main","input_id":input_id,"turn_id":"turn-1","model_ref":{"model_id":"y","catalog_revision":"catalog-1"}})).is_err());
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), bytes);
        assert_eq!(store.commands().len(), 1);
        drop(store);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn discarded_keyed_submit_cannot_reappear_from_a_cold_draft_continuation() {
        let root = root("discarded-keyed");
        let pin = "ab".repeat(32);
        let mut store = Store::open(&root).unwrap();
        store.bind_provider("server", &pin, "assistant").unwrap();
        let input_id = store.keyed_input_id("server", &pin, "main", "send-1").unwrap();
        let mutation = Mutation::Submit {
            conversation_id: "main".into(),
            input_id,
            text: "saved draft".into(),
            mode: wire::Mode::Queued,
            target_turn_id: None,
            model_ref: None,
        };
        let first = store.append_reused("server", mutation.clone()).unwrap();
        store.discard(&first.local_id).unwrap();
        drop(store);
        let mut store = Store::open(&root).unwrap();
        let before = std::fs::read(root.join(OUTBOX_FILE)).unwrap();
        assert!(!String::from_utf8(before.clone()).unwrap().contains("saved draft"));
        assert_eq!(
            store.append_reused("server", mutation.clone()).unwrap_err(),
            "input_discarded"
        );
        assert!(store.commands().is_empty());
        let mut changed = mutation;
        if let Mutation::Submit { text, .. } = &mut changed {
            *text = "changed draft".into();
        }
        assert_eq!(store.append_reused("server", changed).unwrap_err(), "input_id_conflict");
        assert!(store.commands().is_empty());
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), before);
        drop(store);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn owner_metadata_is_durable_immutable_and_preserves_existing_command_identity() {
        let root = root("identity");
        let mut store = Store::open(&root).unwrap();
        let command = store
            .append(
                "server",
                Mutation::Submit {
                    conversation_id: "main".into(),
                    input_id: "in-1".into(),
                    text: "pending".into(),
                    mode: wire::Mode::Queued,
                    target_turn_id: None,
                    model_ref: None,
                },
            )
            .unwrap();
        store.bind_provider("server", &"ab".repeat(32), "assistant-a").unwrap();
        let bytes = std::fs::read(root.join(OUTBOX_FILE)).unwrap();
        let value: Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(value["version"], 2);
        assert_eq!(value["owner"]["provider_instance_id"], "assistant-a");
        assert_eq!(store.commands(), std::slice::from_ref(&command));
        assert!(store.bind_provider("server", &"ab".repeat(32), "assistant-b").is_err());
        assert_eq!(std::fs::read(root.join(OUTBOX_FILE)).unwrap(), bytes);
        drop(store);
        let reopened = Store::open(&root).unwrap();
        assert_eq!(reopened.provider(), Some("assistant-a"));
        assert!(reopened.matches_endpoint("server", &vec!["AB"; 32].join(":")));
        assert!(!reopened.matches_endpoint("server", &"cd".repeat(32)));
        assert_eq!(reopened.commands(), &[command]);
        drop(reopened);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_first_owner_write_cannot_open_gate_or_rebind_before_successful_persistence() {
        let root = root("failure");
        let mut store = Store::open(&root).unwrap();
        let temporary = root.join(format!(".{OUTBOX_FILE}_tmp"));
        std::fs::create_dir(&temporary).unwrap();
        assert!(store.bind_provider("server", &"ab".repeat(32), "assistant-a").is_err());
        assert!(store.requires_provider());
        assert!(!store.owner_persisted);
        assert!(store.bind_provider("server", &"ab".repeat(32), "assistant-b").is_err());
        std::fs::remove_dir(&temporary).unwrap();
        store.bind_provider("server", &"ab".repeat(32), "assistant-a").unwrap();
        assert!(store.owner_persisted);
        drop(store);
        let reopened = Store::open(&root).unwrap();
        assert_eq!(reopened.provider(), Some("assistant-a"));
        drop(reopened);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn malformed_authoritative_owner_is_not_reset_or_adopted_as_legacy() {
        let root = root("invalid");
        let mut store = Store::open(&root).unwrap();
        store.bind_provider("server", &"ab".repeat(32), "assistant-a").unwrap();
        drop(store);
        let path = root.join(OUTBOX_FILE);
        let mut value: Value = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        value["owner"]["provider_instance_id"] = json!("");
        let bytes = serde_json::to_vec(&value).unwrap();
        std::fs::write(&path, &bytes).unwrap();
        assert!(Store::open(&root).is_err());
        assert_eq!(std::fs::read(&path).unwrap(), bytes);
        std::fs::remove_dir_all(root).unwrap();
    }
}

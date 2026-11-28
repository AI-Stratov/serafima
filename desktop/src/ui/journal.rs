use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::bindings::BackendBinding;
use crate::client_state::atomic_write;

pub const FILE_NAME: &str = "commands.json";
const VERSION: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Pending,
    Known,
    Unknown,
    Blocked,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Record {
    pub operation_id: String,
    pub server_id: String,
    pub owner: String,
    pub command_id: String,
    pub input: Value,
    pub expected_resource_revision: Option<String>,
    pub definition_hash: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub binding: Option<BackendBinding>,
    pub request_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub operation_key: Option<String>,
    pub status: Status,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub result: Option<Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
struct JournalFile {
    version: u32,
    records: Vec<Record>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Receipt {
    pub request_id: String,
    pub command_id: String,
    pub input: Value,
    pub before_revision: Option<String>,
    pub resource_revision: Option<String>,
    pub changed: bool,
    pub result: Value,
}

pub struct Journal {
    path: PathBuf,
    records: Vec<Record>,
}

pub struct BeginIntent<'a> {
    pub server_id: &'a str,
    pub owner: &'a str,
    pub command_id: &'a str,
    pub input: Value,
    pub expected_resource_revision: Option<String>,
    pub definition_hash: String,
    pub binding: Option<BackendBinding>,
}

fn now_id(prefix: &str) -> String {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or_default();
    static COUNTER: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let n = COUNTER.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    format!("{prefix}-{nanos:x}-{n:x}")
}

fn validate_operation_keys(records: &[Record]) -> Result<(), String> {
    let mut keys = std::collections::HashSet::new();
    for record in records {
        if let Some(key) = record.operation_key.as_deref() {
            if key.is_empty() || key.len() > 128 || key.chars().any(char::is_control) {
                return Err("Некорректный ключ сохранённого действия".into());
            }
            let binding = record
                .binding
                .as_ref()
                .map(|value| (value.endpoint.as_str(), value.instance_id.as_str()));
            if !keys.insert((
                record.server_id.as_str(),
                record.owner.as_str(),
                record.command_id.as_str(),
                binding,
                key,
            )) {
                return Err("Ключ сохранённого действия повторяется".into());
            }
        }
    }
    Ok(())
}

pub fn new_request_id() -> String {
    now_id("req")
}

impl Journal {
    pub fn open(data_dir: &Path) -> Result<Journal, String> {
        let path = data_dir.join(FILE_NAME);
        let records = match crate::client_state::read_state_file(&path, 256 * 1024 * 1024)? {
            Some(image) => {
                let file: JournalFile = serde_json::from_slice(&image.bytes).map_err(|_| "Журнал команд повреждён")?;
                if file.version != VERSION {
                    return Err("Версия журнала команд не поддерживается".into());
                }
                file.records
            }
            None => Vec::new(),
        };
        validate_operation_keys(&records)?;
        crate::client_state::validate_atomic_temporary(&path)?;
        let mut journal = Journal { path, records };
        let mut changed = false;
        for record in &mut journal.records {
            if record.status == Status::Pending {
                record.status = Status::Unknown;
                record.error = Some("клиент перезапущен до подтверждения".to_string());
                changed = true;
            }
        }
        if changed {
            journal.persist()?;
        }
        Ok(journal)
    }

    pub fn validate_readonly(data_dir: &Path) -> Result<(), String> {
        let path = data_dir.join(FILE_NAME);
        crate::client_state::validate_atomic_temporary(&path)?;
        let Some(image) = crate::client_state::read_state_file(&path, 256 * 1024 * 1024)? else {
            return Ok(());
        };
        let bytes = image.bytes;
        let file: JournalFile = serde_json::from_slice(&bytes).map_err(|_| "Журнал команд повреждён")?;
        if file.version != VERSION {
            return Err(format!("{}: версия {} не поддерживается", path.display(), file.version));
        }
        validate_operation_keys(&file.records)?;
        Ok(())
    }

    pub fn record(&self, operation_id: &str) -> Option<&Record> {
        self.records.iter().find(|r| r.operation_id == operation_id)
    }

    pub fn begin(
        &mut self,
        server_id: &str,
        owner: &str,
        command_id: &str,
        input: Value,
        expected_resource_revision: Option<String>,
        definition_hash: String,
    ) -> Result<(String, String), String> {
        self.begin_bound(BeginIntent {
            server_id,
            owner,
            command_id,
            input,
            expected_resource_revision,
            definition_hash,
            binding: None,
        })
    }

    pub fn begin_bound(&mut self, intent: BeginIntent<'_>) -> Result<(String, String), String> {
        let (operation_id, request_id, _) = self.begin_keyed_bound(intent, None)?;
        Ok((operation_id, request_id))
    }

    pub fn begin_keyed_bound(
        &mut self,
        intent: BeginIntent<'_>,
        operation_key: Option<String>,
    ) -> Result<(String, String, bool), String> {
        let BeginIntent {
            server_id,
            owner,
            command_id,
            input,
            expected_resource_revision,
            definition_hash,
            binding,
        } = intent;
        if let Some(key) = operation_key.as_deref() {
            if key.is_empty() || key.len() > 128 || key.chars().any(char::is_control) {
                return Err("Некорректный ключ действия".into());
            }
            if let Some(record) = self.records.iter().find(|record| {
                record.server_id == server_id
                    && record.owner == owner
                    && record.command_id == command_id
                    && record.binding == binding
                    && record.operation_key.as_deref() == Some(key)
            }) {
                if record.input != input
                    || record.expected_resource_revision != expected_resource_revision
                    || record.definition_hash != definition_hash
                {
                    return Err("Ключ действия уже использован с другими параметрами".into());
                }
                return Ok((record.operation_id.clone(), record.request_id.clone(), false));
            }
        }
        let operation_id = now_id("op");
        let request_id = now_id("req");
        self.records.push(Record {
            operation_id: operation_id.clone(),
            server_id: server_id.to_string(),
            owner: owner.to_string(),
            command_id: command_id.to_string(),
            input,
            expected_resource_revision,
            definition_hash,
            binding,
            request_id: request_id.clone(),
            operation_key,
            status: Status::Pending,
            result: None,
            error: None,
        });
        if let Err(e) = self.persist() {
            self.records.pop();
            return Err(e);
        }
        Ok((operation_id, request_id, true))
    }

    pub fn settle(&mut self, operation_id: &str, outcome: Outcome) -> Result<Status, String> {
        let index = self
            .records
            .iter()
            .position(|r| r.operation_id == operation_id)
            .ok_or_else(|| format!("{operation_id}: нет записи"))?;
        let record = &mut self.records[index];
        match outcome {
            Outcome::Response(value) => match Receipt::parse(&value) {
                Ok(receipt) => {
                    if receipt.matches(record) {
                        record.status = Status::Known;
                        record.result = Some(value);
                    } else {
                        record.status = Status::Blocked;
                        record.error = Some("receipt не совпал с намерением команды".to_string());
                    }
                }
                Err(ReceiptReject::Shape(reason)) => {
                    record.status = Status::Blocked;
                    record.error = Some(reason);
                }
            },
            Outcome::Unknown(diagnostic) => {
                record.status = Status::Unknown;
                record.error = Some(diagnostic);
            }
            Outcome::Blocked(reason) => {
                record.status = Status::Blocked;
                record.error = Some(reason);
            }
        }
        self.persist()?;
        Ok(self.records[index].status)
    }

    pub fn mark_retry(&mut self, operation_id: &str) -> Result<(), String> {
        let record = self
            .records
            .iter_mut()
            .find(|r| r.operation_id == operation_id)
            .ok_or_else(|| format!("{operation_id}: нет записи"))?;
        record.status = Status::Pending;
        record.result = None;
        record.error = None;
        self.persist()
    }

    fn persist(&self) -> Result<(), String> {
        let file = JournalFile {
            version: VERSION,
            records: self.records.clone(),
        };
        let bytes = serde_json::to_vec_pretty(&file).map_err(|e| e.to_string())?;
        atomic_write(&self.path, &bytes).map_err(|e| format!("{}: {e}", self.path.display()))
    }
}

pub enum ReceiptReject {
    Shape(String),
}

pub enum Outcome {
    Response(Value),

    Unknown(String),

    Blocked(String),
}

impl Receipt {
    pub fn parse(value: &Value) -> Result<Receipt, ReceiptReject> {
        let obj = value
            .as_object()
            .ok_or_else(|| ReceiptReject::Shape("receipt не объект".to_string()))?;
        let expected = [
            "request_id",
            "command_id",
            "input",
            "before_revision",
            "resource_revision",
            "changed",
            "result",
        ];
        for key in expected {
            if !obj.contains_key(key) {
                return Err(ReceiptReject::Shape(format!("receipt без поля {key}")));
            }
        }
        if obj.len() != expected.len() {
            return Err(ReceiptReject::Shape("receipt содержит лишние поля".to_string()));
        }
        let string = |key: &str| {
            obj.get(key)
                .and_then(Value::as_str)
                .map(str::to_string)
                .ok_or_else(|| ReceiptReject::Shape(format!("{key} не строка")))
        };
        let revision = |key: &str| match obj.get(key) {
            None | Some(Value::Null) => Ok(None),
            Some(Value::String(s)) => Ok(Some(s.clone())),
            Some(_) => Err(ReceiptReject::Shape(format!("{key} не строка и не null"))),
        };
        Ok(Receipt {
            request_id: string("request_id")?,
            command_id: string("command_id")?,
            input: obj.get("input").cloned().unwrap_or(Value::Null),
            before_revision: revision("before_revision")?,
            resource_revision: revision("resource_revision")?,
            changed: obj
                .get("changed")
                .and_then(Value::as_bool)
                .ok_or_else(|| ReceiptReject::Shape("changed не булево".to_string()))?,
            result: obj.get("result").cloned().unwrap_or(Value::Null),
        })
    }

    pub fn matches(&self, record: &Record) -> bool {
        self.request_id == record.request_id
            && self.command_id == record.command_id
            && self.input == record.input
            && self.before_revision == record.expected_resource_revision
    }
}

pub enum RecoveryOutcome {
    Done(Receipt),
    NotRecorded,
    Bad(String),
}

pub fn parse_recovery(value: &Value) -> RecoveryOutcome {
    let Some(obj) = value.as_object() else {
        return RecoveryOutcome::Bad("ответ recovery не объект".to_string());
    };
    if !obj.contains_key("status") {
        return RecoveryOutcome::Bad("неожиданная форма ответа recovery".to_string());
    }
    match (obj.get("status").and_then(Value::as_str), obj.len()) {
        (Some("not_recorded"), 1) => RecoveryOutcome::NotRecorded,
        (Some("done"), 2) => match obj.get("receipt") {
            Some(receipt) => match Receipt::parse(receipt) {
                Ok(parsed) => RecoveryOutcome::Done(parsed),
                Err(ReceiptReject::Shape(reason)) => RecoveryOutcome::Bad(reason),
            },
            None => RecoveryOutcome::Bad("done без receipt".to_string()),
        },
        _ => RecoveryOutcome::Bad("неизвестный status recovery".to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "serafima-ui-journal-{tag}-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn record_json(status: &str) -> String {
        format!(
            r#"{{"version":1,"records":[{{"operation_id":"op-1","server_id":"srv","owner":"client:body","command_id":"reboot","input":{{}},"expected_resource_revision":null,"definition_hash":"h1","request_id":"req-1","status":"{status}"}}]}}"#
        )
    }

    fn receipt(record: &Record) -> Value {
        json!({
            "request_id": record.request_id,
            "command_id": record.command_id,
            "input": record.input,
            "before_revision": record.expected_resource_revision,
            "resource_revision": "rev-2",
            "changed": true,
            "result": {"ok": true},
        })
    }

    fn sample_record(journal: &Journal) -> Record {
        journal.record("op-1").cloned().unwrap()
    }

    #[test]
    fn pending_becomes_unknown_on_reopen() {
        let dir = temp_dir("reopen");
        std::fs::write(dir.join(FILE_NAME), record_json("pending")).unwrap();
        let journal = Journal::open(&dir).unwrap();
        assert_eq!(sample_record(&journal).status, Status::Unknown);
        assert_eq!(
            sample_record(&journal).error.as_deref(),
            Some("клиент перезапущен до подтверждения")
        );

        let again = Journal::open(&dir).unwrap();
        assert_eq!(sample_record(&again).status, Status::Unknown);
    }

    #[test]
    fn non_pending_status_survives_reopen() {
        let dir = temp_dir("known");
        std::fs::write(dir.join(FILE_NAME), record_json("known")).unwrap();
        let journal = Journal::open(&dir).unwrap();
        assert_eq!(sample_record(&journal).status, Status::Known);
    }

    #[test]
    fn keyed_command_recovers_identity_and_rejects_rebased_input() {
        let dir = temp_dir("keyed");
        let binding = Some(BackendBinding {
            endpoint: "primary".into(),
            instance_id: "workspace".into(),
        });
        let intent = |input, revision: &str, definition: &str| BeginIntent {
            server_id: "srv",
            owner: "client:body",
            command_id: "apply",
            input,
            expected_resource_revision: Some(revision.into()),
            definition_hash: definition.into(),
            binding: binding.clone(),
        };
        let mut journal = Journal::open(&dir).unwrap();
        let first = journal
            .begin_keyed_bound(
                intent(json!({"action":"create"}), "w1", "definition"),
                Some("draft-1".into()),
            )
            .unwrap();
        assert!(first.2);
        drop(journal);
        let mut journal = Journal::open(&dir).unwrap();
        let repeated = journal
            .begin_keyed_bound(
                intent(json!({"action":"create"}), "w1", "definition"),
                Some("draft-1".into()),
            )
            .unwrap();
        assert_eq!((&first.0, &first.1), (&repeated.0, &repeated.1));
        assert!(!repeated.2);
        assert_eq!(journal.record(&first.0).unwrap().status, Status::Unknown);
        let before = std::fs::read(dir.join(FILE_NAME)).unwrap();
        for (input, revision, definition) in [
            (json!({"action":"create"}), "w2", "definition"),
            (json!({"action":"other"}), "w1", "definition"),
            (json!({"action":"create"}), "w1", "changed"),
        ] {
            assert!(
                journal
                    .begin_keyed_bound(intent(input, revision, definition), Some("draft-1".into()))
                    .is_err()
            );
        }
        assert_eq!(std::fs::read(dir.join(FILE_NAME)).unwrap(), before);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn verified_receipt_is_known() {
        let dir = temp_dir("known-receipt");
        std::fs::write(dir.join(FILE_NAME), record_json("pending")).unwrap();
        let mut journal = Journal::open(&dir).unwrap();
        let record = sample_record(&journal);
        let status = journal.settle("op-1", Outcome::Response(receipt(&record))).unwrap();
        assert_eq!(status, Status::Known);
        assert!(sample_record(&journal).result.is_some());
    }

    #[test]
    fn mismatched_receipt_is_blocked() {
        let dir = temp_dir("blocked-receipt");
        std::fs::write(dir.join(FILE_NAME), record_json("pending")).unwrap();
        let mut journal = Journal::open(&dir).unwrap();
        let record = sample_record(&journal);

        let mut foreign = receipt(&record);
        foreign["request_id"] = json!("req-other");
        assert_eq!(
            journal.settle("op-1", Outcome::Response(foreign)).unwrap(),
            Status::Blocked
        );

        let mut extra = receipt(&record);
        extra["unexpected"] = json!(1);
        assert_eq!(
            journal.settle("op-1", Outcome::Response(extra)).unwrap(),
            Status::Blocked
        );

        let mut shifted = receipt(&record);
        shifted["before_revision"] = json!("rev-9");
        assert_eq!(
            journal.settle("op-1", Outcome::Response(shifted)).unwrap(),
            Status::Blocked
        );
        assert!(sample_record(&journal).result.is_none());
    }

    #[test]
    fn service_error_is_unknown_with_diagnostic() {
        let dir = temp_dir("unknown-error");
        std::fs::write(dir.join(FILE_NAME), record_json("pending")).unwrap();
        let mut journal = Journal::open(&dir).unwrap();
        let status = journal
            .settle("op-1", Outcome::Unknown("timeout: ответ не пришёл".to_string()))
            .unwrap();
        assert_eq!(status, Status::Unknown);
        assert_eq!(
            sample_record(&journal).error.as_deref(),
            Some("timeout: ответ не пришёл")
        );
    }

    #[test]
    fn recovery_outcomes() {
        let dir = temp_dir("recovery");
        std::fs::write(dir.join(FILE_NAME), record_json("pending")).unwrap();
        let journal = Journal::open(&dir).unwrap();
        let record = sample_record(&journal);
        match parse_recovery(&json!({"status": "done", "receipt": receipt(&record)})) {
            RecoveryOutcome::Done(parsed) => assert!(parsed.matches(&record)),
            _ => panic!("done с верным receipt"),
        }
        assert!(matches!(
            parse_recovery(&json!({"status": "not_recorded"})),
            RecoveryOutcome::NotRecorded
        ));

        let mut foreign = receipt(&record);
        foreign["request_id"] = json!("req-other");
        match parse_recovery(&json!({"status": "done", "receipt": foreign})) {
            RecoveryOutcome::Done(parsed) => assert!(!parsed.matches(&record)),
            _ => panic!("чужой receipt парсится как Done"),
        }
        assert!(matches!(
            parse_recovery(&json!({"status": "weird"})),
            RecoveryOutcome::Bad(_)
        ));
        assert!(matches!(
            parse_recovery(&json!({"status": "done"})),
            RecoveryOutcome::Bad(_)
        ));
    }
}

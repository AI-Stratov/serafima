use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const PROTOCOL: &str = "serafima.text.v1";
pub const OUTCOMES_PROTOCOL: &str = "serafima.text.v2";
pub const MODELS_PROTOCOL: &str = "serafima.text.v3";
pub const TEXT_MAX_CHARS: usize = 8000;
pub const HISTORY_MAX_LIMIT: u8 = 10;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Deserialize)]
pub enum TextProtocol {
    #[default]
    #[serde(rename = "serafima.text.v1")]
    V1,
    #[serde(rename = "serafima.text.v2")]
    V2,
    #[serde(rename = "serafima.text.v3")]
    V3,
}

impl TextProtocol {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::V1 => PROTOCOL,
            Self::V2 => OUTCOMES_PROTOCOL,
            Self::V3 => MODELS_PROTOCOL,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Hello {
    pub server_id: String,
    pub conversations: Vec<Conversation>,
    pub default_conversation_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Conversation {
    pub conversation_id: String,
    pub title: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct HelloFrame {
    #[serde(rename = "type")]
    kind: String,
    protocol: String,
    server_id: String,
    conversations: Vec<Conversation>,
    default_conversation_id: String,
}

fn non_empty(value: &str, what: &str) -> Result<(), String> {
    if value.trim().is_empty() {
        Err(format!("{what}: пустое значение"))
    } else {
        Ok(())
    }
}

impl Hello {
    pub fn parse(frame: &str, expected_server_id: &str) -> Result<Hello, String> {
        Self::parse_with_protocol(frame, expected_server_id, TextProtocol::V1)
    }

    pub fn parse_with_protocol(frame: &str, expected_server_id: &str, protocol: TextProtocol) -> Result<Hello, String> {
        let raw: HelloFrame = serde_json::from_str(frame).map_err(|e| format!("hello: {e}"))?;
        if raw.kind != "hello" {
            return Err(format!("hello: type {}", raw.kind));
        }
        if raw.protocol != protocol.as_str() {
            return Err(format!(
                "hello: протокол {}, ожидается {}",
                raw.protocol,
                protocol.as_str()
            ));
        }
        let hello = Hello {
            server_id: raw.server_id,
            conversations: raw.conversations,
            default_conversation_id: raw.default_conversation_id,
        };
        hello.validate_directory(expected_server_id)?;
        Ok(hello)
    }

    pub(super) fn validate_directory(&self, expected_server_id: &str) -> Result<(), String> {
        non_empty(&self.server_id, "hello.server_id")?;
        if self.server_id != expected_server_id {
            return Err(format!(
                "hello: server_id {}, ожидается {}",
                self.server_id, expected_server_id
            ));
        }
        for conversation in &self.conversations {
            non_empty(&conversation.conversation_id, "hello.conversation_id")?;
            non_empty(&conversation.title, "hello.title")?;
        }
        let ids: Vec<&str> = self.conversations.iter().map(|c| c.conversation_id.as_str()).collect();
        if ids.len() != ids.iter().collect::<std::collections::HashSet<_>>().len() {
            return Err("hello: conversation_id повторяется".into());
        }
        if !ids.contains(&self.default_conversation_id.as_str()) {
            return Err("hello: default_conversation_id не из списка".into());
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    Queued,
    Interrupt,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ModelRef {
    pub model_id: String,
    pub catalog_revision: String,
}

impl ModelRef {
    fn validate(&self) -> Result<(), String> {
        non_empty(&self.model_id, "model_ref.model_id")?;
        non_empty(&self.catalog_revision, "model_ref.catalog_revision")?;
        if self.model_id.len() > 64
            || self.catalog_revision.len() > 128
            || self.model_id.chars().any(char::is_control)
            || self.catalog_revision.chars().any(char::is_control)
        {
            return Err("Некорректный выбор модели".into());
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
pub enum Mutation {
    Submit {
        conversation_id: String,
        input_id: String,
        text: String,
        mode: Mode,
        #[serde(
            default,
            deserialize_with = "target_turn_id::deserialize",
            skip_serializing_if = "Option::is_none"
        )]
        target_turn_id: Option<String>,
        #[serde(default, skip_serializing_if = "Option::is_none")]
        model_ref: Option<ModelRef>,
    },
    Cancel {
        conversation_id: String,
        turn_id: String,
    },
    Get {
        conversation_id: String,
        turn_id: String,
    },
    History {
        conversation_id: String,
        before_seq: Option<u64>,
        limit: u8,
    },
}

mod target_turn_id {
    use serde::Deserialize;
    use serde::de::{Deserializer, Error, Visitor};
    use std::fmt;

    pub fn deserialize<'de, D: Deserializer<'de>>(d: D) -> Result<Option<String>, D::Error> {
        struct V;
        impl<'de> Visitor<'de> for V {
            type Value = Option<String>;
            fn expecting(&self, f: &mut fmt::Formatter) -> fmt::Result {
                f.write_str("target_turn_id строкой или отсутствие поля")
            }
            fn visit_some<D_: Deserializer<'de>>(self, d: D_) -> Result<Self::Value, D_::Error> {
                String::deserialize(d).map(Some)
            }
            fn visit_none<E: Error>(self) -> Result<Self::Value, E> {
                Err(E::custom("target_turn_id не может быть null"))
            }
            fn visit_unit<E: Error>(self) -> Result<Self::Value, E> {
                Err(E::custom("target_turn_id не может быть null"))
            }
        }
        d.deserialize_option(V)
    }
}

impl Mutation {
    pub fn validate(&self) -> Result<(), String> {
        match self {
            Mutation::Submit {
                conversation_id,
                input_id,
                text,
                mode,
                target_turn_id,
                model_ref,
            } => {
                if let Some(model_ref) = model_ref {
                    model_ref.validate()?;
                }
                non_empty(conversation_id, "submit.conversation_id")?;
                non_empty(input_id, "submit.input_id")?;
                if text.trim().is_empty() {
                    return Err("submit: text пуст после strip".into());
                }
                let chars = text.chars().count();
                if chars > TEXT_MAX_CHARS {
                    return Err(format!("submit: text {chars} символов, лимит {TEXT_MAX_CHARS}"));
                }
                match (mode, target_turn_id) {
                    (Mode::Queued, None) => Ok(()),
                    (Mode::Queued, Some(_)) => Err("submit: target_turn_id задаётся только с mode interrupt".into()),
                    (Mode::Interrupt, Some(target)) => non_empty(target, "submit.target_turn_id"),
                    (Mode::Interrupt, None) => Err("submit: interrupt требует точный target_turn_id".into()),
                }
            }
            Mutation::Cancel {
                conversation_id,
                turn_id,
            }
            | Mutation::Get {
                conversation_id,
                turn_id,
            } => {
                non_empty(conversation_id, "conversation_id")?;
                non_empty(turn_id, "turn_id")
            }
            Mutation::History {
                conversation_id,
                before_seq,
                limit,
            } => {
                non_empty(conversation_id, "history.conversation_id")?;
                if before_seq == &Some(0) {
                    return Err("history: before_seq null или положительное число".into());
                }
                if *limit == 0 || *limit > HISTORY_MAX_LIMIT {
                    return Err(format!("history: limit 1..{HISTORY_MAX_LIMIT}"));
                }
                Ok(())
            }
        }
    }

    pub fn to_wire_request(&self, request_id: &str) -> Result<String, serde_json::Error> {
        serde_json::to_string(&RequestFrame {
            request_id,
            mutation: self,
        })
    }
}

#[derive(Serialize)]
struct RequestFrame<'a> {
    request_id: &'a str,
    #[serde(flatten)]
    mutation: &'a Mutation,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Response {
    Ok {
        request_id: String,
        result: Value,
    },
    Err {
        request_id: String,
        code: String,
        message: String,
    },
}

impl Response {
    pub fn parse(frame: &str) -> Result<Response, String> {
        let value: Value = serde_json::from_str(frame).map_err(|e| format!("response: {e}"))?;
        let object = value.as_object().ok_or_else(|| "response: не объект".to_string())?;
        let request_id = object
            .get("request_id")
            .and_then(Value::as_str)
            .filter(|s| !s.trim().is_empty())
            .ok_or_else(|| "response: пустой request_id".to_string())?
            .to_string();
        match object.get("ok") {
            Some(Value::Bool(true)) => {
                only_keys(object, &["request_id", "ok", "result"])?;
                let result = object.get("result").ok_or_else(|| "response: нет result".to_string())?;
                if !result.is_object() {
                    return Err("response: result не объект".into());
                }
                Ok(Response::Ok {
                    request_id,
                    result: result.clone(),
                })
            }
            Some(Value::Bool(false)) => {
                only_keys(object, &["request_id", "ok", "error"])?;
                let error = object
                    .get("error")
                    .ok_or_else(|| "response: нет error".to_string())?
                    .as_object()
                    .ok_or_else(|| "response: error не объект".to_string())?;
                only_keys(error, &["code", "message"])?;
                let code = str_field(error, "code")?;
                let message = str_field(error, "message")?;
                Ok(Response::Err {
                    request_id,
                    code,
                    message,
                })
            }
            Some(_) => Err("response: ok не булево".into()),
            None => Err("response: нет ok".into()),
        }
    }
}

fn only_keys(object: &serde_json::Map<String, Value>, allowed: &[&str]) -> Result<(), String> {
    for key in object.keys() {
        if !allowed.contains(&key.as_str()) {
            return Err(format!("response: неизвестное поле {key}"));
        }
    }
    Ok(())
}

fn str_field(object: &serde_json::Map<String, Value>, name: &str) -> Result<String, String> {
    object
        .get(name)
        .and_then(Value::as_str)
        .filter(|s| !s.trim().is_empty())
        .map(str::to_string)
        .ok_or_else(|| format!("response: пустой {name}"))
}

pub fn canonical_json(value: &Value) -> Vec<u8> {
    fn push(value: &Value, out: &mut Vec<u8>) {
        match value {
            Value::Object(map) => {
                out.push(b'{');
                let mut keys: Vec<&str> = map.keys().map(String::as_str).collect();
                keys.sort_unstable();
                for (index, key) in keys.iter().enumerate() {
                    if index > 0 {
                        out.push(b',');
                    }
                    push(&Value::String((*key).into()), out);
                    out.push(b':');
                    push(&map[*key], out);
                }
                out.push(b'}');
            }
            Value::Array(items) => {
                out.push(b'[');
                for (index, item) in items.iter().enumerate() {
                    if index > 0 {
                        out.push(b',');
                    }
                    push(item, out);
                }
                out.push(b']');
            }
            other => out.extend(serde_json::to_vec(other).expect("скаляр JSON сериализуется")),
        }
    }
    let mut out = Vec::new();
    push(value, &mut out);
    out
}

pub fn intent_sha256(server_id: &str, mutation: &Mutation) -> String {
    let value = serde_json::json!({ "mutation": mutation, "server_id": server_id });
    let bytes = canonical_json(&value);
    ring::digest::digest(&ring::digest::SHA256, &bytes)
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnState {
    Queued,
    Running,
    Answered,
    Failed,
    Cancelled,
    Interrupted,
}

impl TurnState {
    pub fn parse(value: &str) -> Result<TurnState, String> {
        match value {
            "queued" => Ok(TurnState::Queued),
            "running" => Ok(TurnState::Running),
            "answered" => Ok(TurnState::Answered),
            "failed" => Ok(TurnState::Failed),
            "cancelled" => Ok(TurnState::Cancelled),
            "interrupted" => Ok(TurnState::Interrupted),
            other => Err(format!("state {other}: неизвестное состояние turn")),
        }
    }

    pub fn is_terminal(self) -> bool {
        !matches!(self, TurnState::Queued | TurnState::Running)
    }

    pub fn as_str(self) -> &'static str {
        match self {
            TurnState::Queued => "queued",
            TurnState::Running => "running",
            TurnState::Answered => "answered",
            TurnState::Failed => "failed",
            TurnState::Cancelled => "cancelled",
            TurnState::Interrupted => "interrupted",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct EntryView {
    pub conversation_id: String,
    pub turn_id: String,
    pub accepted_seq: u64,
    pub state: TurnState,

    pub source_id: String,
    pub raw: Value,
}

fn positive_int(value: Option<&Value>, what: &str) -> Result<u64, String> {
    match value.and_then(Value::as_u64) {
        Some(n) if n > 0 => Ok(n),
        _ => Err(format!("{what}: положительное число")),
    }
}

fn nullable_positive_int(value: Option<&Value>, what: &str) -> Result<Option<u64>, String> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(v) if v.as_u64().is_some_and(|n| n > 0) => Ok(v.as_u64()),
        _ => Err(format!("{what}: null или положительное число")),
    }
}

pub fn parse_entry(value: &Value) -> Result<EntryView, String> {
    parse_entry_with_protocol(value, TextProtocol::V1)
}

pub fn parse_entry_with_protocol(value: &Value, protocol: TextProtocol) -> Result<EntryView, String> {
    let object = value.as_object().ok_or_else(|| "entry: не объект".to_string())?;
    const KEYS: [&str; 9] = [
        "conversation_id",
        "turn_id",
        "accepted_seq",
        "execution_seq",
        "state",
        "cancel_requested",
        "trigger",
        "reply",
        "error",
    ];
    if object.len() != KEYS.len() || KEYS.iter().any(|key| !object.contains_key(*key)) {
        return Err("entry: ключи не совпадают с формой TextEntry".into());
    }
    let conversation_id = object["conversation_id"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| "entry.conversation_id: непустая строка".to_string())?
        .to_string();
    let turn_id = object["turn_id"]
        .as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| "entry.turn_id: непустая строка".to_string())?
        .to_string();
    let accepted_seq = positive_int(object.get("accepted_seq"), "entry.accepted_seq")?;
    let _execution_seq = nullable_positive_int(object.get("execution_seq"), "entry.execution_seq")?;
    let state = TurnState::parse(
        object["state"]
            .as_str()
            .ok_or_else(|| "entry.state: строка".to_string())?,
    )?;
    if !object["cancel_requested"].is_boolean() {
        return Err("entry.cancel_requested: булево".into());
    }
    let trigger = object["trigger"]
        .as_object()
        .ok_or_else(|| "entry.trigger: объект".to_string())?;
    let source_id = match trigger.get("kind").and_then(Value::as_str) {
        Some("user_input") => {
            only_keys(trigger, &["kind", "input_id", "text"])?;
            str_field(trigger, "text")?;
            str_field(trigger, "input_id")?
        }
        Some("work_result") if protocol == TextProtocol::V1 => {
            only_keys(trigger, &["kind", "event_id", "accepted_result_ref", "goal"])?;
            str_field(trigger, "accepted_result_ref")?;
            str_field(trigger, "goal")?;
            str_field(trigger, "event_id")?
        }
        Some("programmatic") if matches!(protocol, TextProtocol::V2 | TextProtocol::V3) => {
            only_keys(trigger, &["kind", "event_id", "source_ref", "event_kind", "payload"])?;
            bounded_string(trigger, "event_id", 1024)?;
            bounded_string(trigger, "source_ref", 4096)?;
            bounded_string(trigger, "event_kind", 256)?;
            if !trigger["payload"].is_object() {
                return Err("entry.trigger.payload: JSON объект".into());
            }
            bounded_payload(
                &trigger["payload"],
                0,
                &mut PayloadBudget {
                    nodes: 0,
                    string_bytes: 0,
                },
            )?;
            str_field(trigger, "event_id")?
        }
        _ => return Err(format!("entry.trigger.kind: не поддерживается в {}", protocol.as_str())),
    };
    for field in ["reply", "error"] {
        if !object[field].is_null() && !object[field].is_object() {
            return Err(format!("entry.{field}: null или объект"));
        }
    }
    Ok(EntryView {
        conversation_id,
        turn_id,
        accepted_seq,
        state,
        source_id,
        raw: value.clone(),
    })
}

fn bounded_string(object: &serde_json::Map<String, Value>, key: &str, maximum: usize) -> Result<(), String> {
    let value = str_field(object, key)?;
    if value.trim().is_empty() || value.len() > maximum {
        return Err(format!("entry.trigger.{key}: непустая строка до {maximum} UTF-8 байт"));
    }
    Ok(())
}

struct PayloadBudget {
    nodes: usize,
    string_bytes: usize,
}

fn bounded_payload(value: &Value, depth: usize, budget: &mut PayloadBudget) -> Result<(), String> {
    if depth > 16 {
        return Err("entry.trigger.payload: глубже 16".into());
    }
    budget.nodes += 1;
    if budget.nodes > 4096 {
        return Err("entry.trigger.payload: больше 4096 JSON значений".into());
    }
    match value {
        Value::Array(items) => {
            for item in items {
                bounded_payload(item, depth + 1, budget)?;
            }
        }
        Value::Object(items) => {
            for (key, item) in items {
                budget.string_bytes += key.len();
                bounded_payload(item, depth + 1, budget)?;
            }
        }
        Value::String(value) => budget.string_bytes += value.len(),
        Value::Number(number)
            if number.as_i64().is_some_and(|n| n.unsigned_abs() > 9007199254740991)
                || number.as_u64().is_some_and(|n| n > 9007199254740991)
                || number
                    .as_f64()
                    .is_some_and(|n| n.fract() == 0.0 && n.abs() > 9007199254740991.0) =>
        {
            return Err("entry.trigger.payload: число вне JSON safe integer".into());
        }
        _ => {}
    }
    if budget.string_bytes > 65536 {
        return Err("entry.trigger.payload: строки и ключи длиннее 65536 UTF-8 байт".into());
    }
    Ok(())
}

pub fn parse_get_result(value: &Value) -> Result<EntryView, String> {
    parse_entry(value)
}

pub fn parse_get_result_with_protocol(value: &Value, protocol: TextProtocol) -> Result<EntryView, String> {
    parse_entry_with_protocol(value, protocol)
}

pub fn parse_history_result(value: &Value) -> Result<(Vec<EntryView>, Option<u64>), String> {
    parse_history_result_with_protocol(value, TextProtocol::V1)
}

pub fn parse_history_result_with_protocol(
    value: &Value,
    protocol: TextProtocol,
) -> Result<(Vec<EntryView>, Option<u64>), String> {
    let object = value.as_object().ok_or_else(|| "history: не объект".to_string())?;
    if object.len() != 2 || !object.contains_key("entries") || !object.contains_key("next_before_seq") {
        return Err("history: ключи не совпадают с формой {entries, next_before_seq}".into());
    }
    let mut entries = Vec::new();
    for item in object["entries"]
        .as_array()
        .ok_or_else(|| "history.entries: массив".to_string())?
    {
        entries.push(parse_entry_with_protocol(item, protocol)?);
    }
    let next_before_seq = nullable_positive_int(object.get("next_before_seq"), "history.next_before_seq")?;
    Ok((entries, next_before_seq))
}

use std::collections::HashMap;

use serde_json::{Value, json};

use crate::ui::bindings::BridgeCtx;
use crate::ui::config::UiConfig;
use crate::ui::controller::Controller;
use crate::ui::controller::DraftKeyWire;
use crate::ui::error::UiError;

pub struct Probe {
    controller: Controller,
    stream_seq: HashMap<String, u64>,
    pending: Vec<Value>,
    text_events: Option<tokio::sync::broadcast::Receiver<Value>>,
}

fn err(code: &str, message: impl Into<String>) -> UiError {
    UiError::new(code, message)
}

fn value_object(input: &Value) -> Result<&serde_json::Map<String, Value>, UiError> {
    input
        .as_object()
        .ok_or_else(|| err("bad_request", "input должен быть объектом"))
}

fn string_field(input: &serde_json::Map<String, Value>, key: &str) -> Result<String, UiError> {
    Ok(input
        .get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| err("bad_request", format!("input.{key} должен быть строкой")))?
        .to_string())
}

impl Probe {
    pub fn new(config: UiConfig) -> Result<Probe, String> {
        Self::with_controller(Controller::start(config)?)
    }

    pub fn new_with_profile(config: UiConfig, profile: &str) -> Result<Probe, String> {
        Self::with_controller(Controller::start_with_profile(config, profile)?)
    }

    fn with_controller(controller: Controller) -> Result<Probe, String> {
        Ok(Probe {
            controller,
            stream_seq: HashMap::new(),
            pending: Vec::new(),
            text_events: None,
        })
    }

    pub fn drain_events(&mut self) -> Vec<Value> {
        std::mem::take(&mut self.pending)
    }

    fn next_seq(&mut self, stream: &str) -> u64 {
        let entry = self.stream_seq.entry(stream.to_string()).or_insert(0);
        *entry += 1;
        *entry
    }

    fn emit(&mut self, stream: &str, payload: Value) {
        let seq = self.next_seq(stream);
        self.pending
            .push(json!({"type": "event", "stream": stream, "seq": seq, "payload": payload}));
    }

    pub async fn dispatch(&mut self, method: &str, input: &Value) -> Result<Value, UiError> {
        let result = match method {
            "text.events" => self.text_events(input),
            "bridge.attach" => self.attach(input).await,
            "bridge.events" => self.events(input),
            "catalog.get" => self.controller.catalog_get().await.map(|state| state.value),
            "catalog.query" => {
                let parsed = self.parse_call(input, "query_id");
                match parsed {
                    Ok((ctx, query_id, rest)) => {
                        self.controller
                            .query(&ctx, &query_id, rest.get("input").cloned().unwrap_or(json!({})))
                            .await
                    }
                    Err(e) => Err(e),
                }
            }
            "catalog.command" => {
                let parsed = self.parse_call(input, "command_id");
                match parsed {
                    Ok((ctx, command_id, rest)) => {
                        self.controller
                            .command(
                                &ctx,
                                &command_id,
                                rest.get("input").cloned().unwrap_or(json!({})),
                                rest.get("expected_resource_revision")
                                    .and_then(Value::as_str)
                                    .map(str::to_string),
                            )
                            .await
                    }
                    Err(e) => Err(e),
                }
            }
            "credential.command" => {
                let (ctx, operation, rest) = self.parse_call(input, "operation")?;
                self.controller
                    .credential_command(&ctx, &operation, rest.get("input").cloned().unwrap_or(json!({})))
                    .await
            }
            "catalog.command_status" => {
                let parsed = self.parse_call(input, "operation_id");
                match parsed {
                    Ok((ctx, operation_id, _)) => self.controller.command_status(&ctx, &operation_id).await,
                    Err(e) => Err(e),
                }
            }
            "catalog.command_status_with_recovery" => {
                let (ctx, operation_id, _) = self.parse_call(input, "operation_id")?;
                self.controller.command_status_with_recovery(&ctx, &operation_id).await
            }
            "catalog.command_retry" => {
                let parsed = self.parse_call(input, "operation_id");
                match parsed {
                    Ok((ctx, operation_id, _)) => self.controller.retry_command(&ctx, &operation_id).await,
                    Err(e) => Err(e),
                }
            }
            "catalog.command_recover" => {
                let parsed = self.parse_call(input, "operation_id");
                match parsed {
                    Ok((ctx, operation_id, _)) => self.controller.recover_command(&ctx, &operation_id).await,
                    Err(e) => Err(e),
                }
            }
            "catalog.docs_read" => {
                let parsed = self.parse_call(input, "doc_id");
                match parsed {
                    Ok((ctx, doc_id, rest)) => {
                        let section_id = rest
                            .get("section_id")
                            .and_then(Value::as_str)
                            .ok_or_else(|| err("bad_request", "input.section_id должен быть строкой"))?;
                        self.controller.docs_read(&ctx, &doc_id, section_id).await
                    }
                    Err(e) => Err(e),
                }
            }
            "catalog.draft_read" => {
                let parsed = self.parse_draft(input);
                match parsed {
                    Ok((ctx, key)) => self.controller.draft_read(&ctx, &key).map(|entry| entry.map(|entry| entry["value"].clone()).unwrap_or(Value::Null)),
                    Err(e) => Err(e),
                }
            }
            "catalog.draft_save" => {
                let parsed = self.parse_draft(input);
                match parsed {
                    Ok((ctx, key)) => {
                        let value = input.get("value").cloned().unwrap_or(Value::Null);
                        let version = input
                            .get("draft_schema_version")
                            .and_then(Value::as_str)
                            .unwrap_or("1")
                            .to_string();
                        self.controller
                            .draft_save(&ctx, &key, value, version)
                            .map(|_| Value::Null)
                    }
                    Err(e) => Err(e),
                }
            }
            "catalog.draft_delete" => {
                let parsed = self.parse_draft(input);
                match parsed {
                    Ok((ctx, key)) => self.controller.draft_delete(&ctx, &key).map(|removed| json!(removed)),
                    Err(e) => Err(e),
                }
            }
            "text.snapshot" => self.controller.text_snapshot().await,
            "text.submit" => {
                let obj = value_object(input)?;
                let conversation_id = string_field(obj, "conversation_id")?;
                let text = string_field(obj, "text")?;
                let mode = obj.get("mode").and_then(Value::as_str).map(str::to_string);
                let target = obj.get("target_turn_id").and_then(Value::as_str).map(str::to_string);
                self.controller.text_submit(conversation_id, text, mode, target).await
            }
            "text.cancel" => {
                let obj = value_object(input)?;
                let conversation_id = string_field(obj, "conversation_id")?;
                let turn_id = string_field(obj, "turn_id")?;
                self.controller.text_cancel(conversation_id, turn_id).await
            }
            "text.read" => {
                let obj = value_object(input)?;
                let kind = string_field(obj, "kind")?;
                let conversation_id = string_field(obj, "conversation_id")?;
                let turn_id = obj.get("turn_id").and_then(Value::as_str).map(str::to_string);
                let before_seq = obj.get("before_seq").and_then(Value::as_u64);
                let limit = obj.get("limit").and_then(Value::as_u64).map(|v| v as u8);
                self.controller
                    .text_read(kind, conversation_id, turn_id, before_seq, limit)
                    .await
            }
            "text.retry" => {
                let local_id = string_field(value_object(input)?, "local_id")?;
                self.controller.text_retry(local_id).await
            }
            "text.discard" => {
                let local_id = string_field(value_object(input)?, "local_id")?;
                self.controller.text_discard(local_id).await
            }
            other => Err(err("unknown_method", format!("метод '{other}' не входит в allowlist"))),
        };
        if let Ok(status) = &result {
            self.emit_command_event(method, status);
        }
        result
    }

    fn emit_command_event(&mut self, method: &str, status: &Value) {
        if method != "catalog.command" && method != "catalog.command_retry" {
            return;
        }
        let mut payload = json!({
            "operation_id": status.get("operation_id").cloned().unwrap_or(Value::Null),
            "status": status.get("status").cloned().unwrap_or(Value::Null),
        });
        if let Some(receipt) = status.get("receipt") {
            if let Some(revision) = receipt.get("resource_revision") {
                payload["resource_revision"] = revision.clone();
            }
        }
        self.emit("catalog", payload);
    }

    async fn attach(&mut self, input: &Value) -> Result<Value, UiError> {
        let obj = value_object(input)?;
        let stream = string_field(obj, "stream")?;
        if !obj.contains_key("window") {
            return Err(err("bad_request", "input.window обязателен"));
        }
        let snapshot = self.controller.catalog_get().await?;
        let cursor = self.stream_seq.get(&stream).copied().unwrap_or(0);
        self.pending
            .retain(|event| event.get("seq").and_then(Value::as_u64).unwrap_or(0) > cursor);
        Ok(json!({"snapshot": snapshot.value, "revision": snapshot.revision, "cursor": cursor}))
    }

    fn text_events(&mut self, input: &Value) -> Result<Value, UiError> {
        let obj = value_object(input)?;
        let cursor = obj.get("cursor").and_then(Value::as_u64).unwrap_or(0);
        let limit = obj.get("limit").and_then(Value::as_u64).unwrap_or(100).min(500) as usize;
        if self.text_events.is_none() {
            self.text_events = Some(self.controller.text_events());
        }
        let receiver = self.text_events.as_mut().expect("подписка");
        let mut events = Vec::new();
        loop {
            match receiver.try_recv() {
                Ok(event) => {
                    if event.get("seq").and_then(Value::as_u64).unwrap_or(0) > cursor {
                        events.push(event);
                    }
                    if events.len() >= limit {
                        break;
                    }
                }
                Err(tokio::sync::broadcast::error::TryRecvError::Empty) => break,
                Err(tokio::sync::broadcast::error::TryRecvError::Lagged(dropped)) => {
                    events.push(json!({ "gap": dropped }));
                    break;
                }
                Err(tokio::sync::broadcast::error::TryRecvError::Closed) => break,
            }
        }
        Ok(json!({ "events": events }))
    }

    fn events(&mut self, input: &Value) -> Result<Value, UiError> {
        let obj = value_object(input)?;
        let stream = string_field(obj, "stream")?;
        let cursor = obj.get("cursor").and_then(Value::as_u64).unwrap_or(0);
        let limit = obj.get("limit").and_then(Value::as_u64).unwrap_or(100).min(500) as usize;
        let mut events = Vec::new();
        let mut next_cursor = cursor;
        let mut dropped = false;
        self.pending.retain(|event| {
            let seq = event.get("seq").and_then(Value::as_u64).unwrap_or(0);
            if event.get("stream").and_then(Value::as_str) != Some(stream.as_str()) {
                return true;
            }
            if seq <= cursor {
                dropped = true;
                return false;
            }
            if events.len() < limit {
                next_cursor = seq;
                events.push(event.clone());
                return false;
            }
            true
        });
        let _ = dropped;
        Ok(json!({"events": events, "cursor": next_cursor}))
    }

    fn parse_call(&self, input: &Value, key: &str) -> Result<(BridgeCtx, String, Value), UiError> {
        let obj = value_object(input)?;
        let ctx: BridgeCtx = serde_json::from_value(obj.get("ctx").cloned().unwrap_or(Value::Null))
            .map_err(|e| err("bad_request", format!("ctx: {e}")))?;
        let field = string_field(obj, key)?;
        Ok((ctx, field, Value::Object(obj.clone())))
    }

    fn parse_draft(&self, input: &Value) -> Result<(BridgeCtx, DraftKeyWire), UiError> {
        let obj = value_object(input)?;
        let ctx: BridgeCtx = serde_json::from_value(obj.get("ctx").cloned().unwrap_or(Value::Null))
            .map_err(|e| err("bad_request", format!("ctx: {e}")))?;
        let key: DraftKeyWire = serde_json::from_value(obj.get("key").cloned().unwrap_or(Value::Null))
            .map_err(|e| err("bad_request", format!("key: {e}")))?;
        Ok((ctx, key))
    }
}

pub fn parse_request(line: &str) -> Result<(String, String, Value), UiError> {
    let value: Value = serde_json::from_str(line).map_err(|e| err("bad_request", format!("строка не JSON: {e}")))?;
    let obj = value
        .as_object()
        .ok_or_else(|| err("bad_request", "кадр должен быть объектом"))?;
    if obj.get("type").and_then(Value::as_str) != Some("request") {
        return Err(err("bad_request", "type должен быть 'request'"));
    }
    let id = obj
        .get("id")
        .and_then(Value::as_str)
        .ok_or_else(|| err("bad_request", "id должен быть строкой"))?
        .to_string();
    let method = obj
        .get("method")
        .and_then(Value::as_str)
        .ok_or_else(|| err("bad_request", "method должен быть строкой"))?
        .to_string();
    let input = obj.get("input").cloned().unwrap_or(json!({}));
    if !input.is_object() {
        return Err(err("bad_request", "input должен быть объектом"));
    }
    Ok((id, method, input))
}

pub fn response(id: &str, result: Result<Value, UiError>) -> Value {
    match result {
        Ok(value) => json!({"type": "response", "id": id, "ok": true, "result": value}),
        Err(e) => json!({
            "type": "response",
            "id": id,
            "ok": false,
            "error": {"code": e.code, "message": e.message},
        }),
    }
}

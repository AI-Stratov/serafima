//! Передача ключа подключения без журнала и автоматического повтора.

use serde_json::Value;

use super::UiError;

pub const FEATURE: &str = "gitlab.credentials.v1";
pub const REPLACE: &str = "gitlab.credentials.replace";
pub const REMOVE: &str = "gitlab.credentials.remove";

pub fn is_operation(operation: &str) -> bool {
    matches!(operation, REPLACE | REMOVE)
}

pub struct Request {
    pub input: Value,
    request_id: String,
    instance_url: Option<String>,
}

impl Request {
    pub fn parse(operation: &str, input: Value) -> Result<Self, UiError> {
        let invalid = || UiError::new("bad_request", "Некорректные данные подключения");
        let object = input.as_object().ok_or_else(invalid)?;
        let keys: &[&str] = match operation {
            REPLACE => &["request_id", "expected_resource_revision", "base_url", "token"],
            REMOVE => &["request_id", "expected_resource_revision"],
            _ => return Err(UiError::new("unsupported", "Операция подключения недоступна")),
        };
        if object.len() != keys.len() || !keys.iter().all(|key| object.contains_key(*key)) {
            return Err(invalid());
        }
        let request_id = object["request_id"].as_str().ok_or_else(invalid)?;
        if request_id.is_empty()
            || request_id.chars().count() > 128
            || !object["expected_resource_revision"].as_str().is_some_and(revision)
        {
            return Err(invalid());
        }
        let instance_url = if operation == REPLACE {
            let token = object["token"].as_str().ok_or_else(invalid)?;
            let url = object["base_url"].as_str().ok_or_else(invalid)?;
            if token.is_empty()
                || token.len() > 16384
                || !token.bytes().all(|b| (33..=126).contains(&b))
                || !url.starts_with("https://")
                || url.len() > 8192
                || url.bytes().any(|b| b.is_ascii_whitespace() || b.is_ascii_control())
            {
                return Err(invalid());
            }
            Some(url.trim_end_matches('/').to_string())
        } else {
            None
        };
        Ok(Self {
            request_id: request_id.to_string(),
            instance_url,
            input,
        })
    }

    pub fn receipt(&self, value: Value) -> Result<Value, UiError> {
        let invalid = || {
            UiError::new(
                "outcome_unknown",
                "Не удалось подтвердить изменение подключения. Проверь его состояние",
            )
        };
        let object = value.as_object().ok_or_else(invalid)?;
        let keys = [
            "request_id",
            "resource_revision",
            "configured",
            "instance_url",
            "changed",
        ];
        if object.len() != keys.len()
            || !keys.iter().all(|key| object.contains_key(*key))
            || object["request_id"].as_str() != Some(self.request_id.as_str())
            || !object["resource_revision"].as_str().is_some_and(revision)
            || object["configured"].as_bool() != Some(self.instance_url.is_some())
            || object["changed"].as_bool().is_none()
        {
            return Err(invalid());
        }
        match &self.instance_url {
            Some(expected) if object["instance_url"].as_str() == Some(expected.as_str()) => Ok(value),
            None if object["instance_url"].is_null() => Ok(value),
            _ => Err(invalid()),
        }
    }
}

fn revision(value: &str) -> bool {
    value
        .strip_prefix('g')
        .is_some_and(|n| !n.is_empty() && n.len() <= 13 && !n.starts_with('0') && n.bytes().all(|b| b.is_ascii_digit()))
}

pub fn safe_error(error: UiError, write_attempted: bool) -> UiError {
    let (code, message) = match error.code.as_str() {
        "bad_request" => ("bad_request", "Проверь данные подключения"),
        "stale_revision" => ("stale_revision", "Подключение изменилось. Обнови его состояние"),
        "request_id_conflict" => (
            "request_id_conflict",
            "Запрос подключения уже использован. Обнови состояние",
        ),
        "unsupported" => ("unsupported", "Обнови сервер для настройки подключения"),
        "disconnected" | "actor_down" if !write_attempted => ("disconnected", "Нет связи. Ключ не отправлен"),
        _ => (
            "outcome_unknown",
            "Не удалось подтвердить изменение подключения. Проверь его состояние",
        ),
    };
    UiError::new(code, message)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn input() -> Value {
        json!({"request_id":"operation-1","expected_resource_revision":"g1","base_url":"https://gitlab.example/","token":"credential-canary"})
    }

    #[test]
    fn rejects_echoed_secret_and_foreign_receipts() {
        let request = Request::parse(REPLACE, input()).unwrap();
        let receipt = json!({"request_id":"operation-1","resource_revision":"g2","configured":true,"instance_url":"https://gitlab.example","changed":true});
        assert_eq!(request.receipt(receipt.clone()).unwrap(), receipt);
        for (key, value) in [
            ("request_id", json!("foreign")),
            ("instance_url", json!("credential-canary")),
            ("token", json!("credential-canary")),
        ] {
            let mut bad = receipt.clone();
            bad[key] = value;
            let error = request.receipt(bad).unwrap_err();
            assert_eq!(error.code, "outcome_unknown");
            assert!(!error.message.contains("credential-canary"));
        }
    }

    #[test]
    fn invalid_inputs_and_peer_errors_never_echo_values() {
        for op in ["credential-canary", REPLACE, REMOVE] {
            let mut bad = input();
            bad["expected_resource_revision"] = json!("credential-canary");
            let error = Request::parse(op, bad).err().unwrap();
            assert!(!error.message.contains("credential-canary"));
        }
        for sent in [false, true] {
            for code in [
                "bad_request",
                "stale_revision",
                "request_id_conflict",
                "unsupported",
                "disconnected",
                "credential-canary",
            ] {
                let error = safe_error(UiError::new(code, "credential-canary"), sent);
                assert!(!error.code.contains("credential-canary") && !error.message.contains("credential-canary"));
            }
        }
        assert_eq!(
            safe_error(UiError::new("disconnected", "lost"), false).code,
            "disconnected"
        );
        assert_eq!(
            safe_error(UiError::new("disconnected", "lost"), true).code,
            "outcome_unknown"
        );
    }
}

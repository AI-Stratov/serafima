use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct UiError {
    pub code: String,
    pub message: String,
}

impl UiError {
    pub fn message(message: String) -> Self {
        Self {
            code: "ui_state".to_string(),
            message,
        }
    }

    pub fn new(code: &str, message: impl Into<String>) -> UiError {
        UiError {
            code: code.to_string(),
            message: message.into(),
        }
    }
}

impl std::fmt::Display for UiError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code, self.message)
    }
}

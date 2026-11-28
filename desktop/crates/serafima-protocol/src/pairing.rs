use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::{Deserialize, Serialize};

const PREFIX: &str = "serafima:";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Pairing {
    pub url: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fingerprint: Option<String>,
    pub token: String,

    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub role: Option<KeyRole>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum KeyRole {
    Body,
}

impl Pairing {
    pub fn key(&self) -> String {
        let json = serde_json::to_vec(self).expect("ключ связи всегда сериализуется");
        format!("{PREFIX}{}", URL_SAFE_NO_PAD.encode(json))
    }

    pub fn parse(key: &str) -> Result<Self, String> {
        let body = key
            .trim()
            .strip_prefix(PREFIX)
            .ok_or("Это не ключ связи: он начинается с serafima:")?;
        let json = URL_SAFE_NO_PAD
            .decode(body.trim())
            .map_err(|_| "Ключ связи повреждён: скопируй его целиком.")?;
        serde_json::from_slice(&json).map_err(|_| "Ключ связи повреждён: скопируй его целиком.".into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_round_trips_and_garbage_is_refused() {
        let p = Pairing {
            url: "wss://127.0.0.1:7878/ws".into(),
            fingerprint: Some("AB:CD".into()),
            token: "t0k".into(),
            role: None,
        };
        assert_eq!(Pairing::parse(&format!("  {}\n", p.key())).unwrap(), p);
        let ca = Pairing {
            fingerprint: None,
            ..p.clone()
        };
        assert!(ca.key().len() < p.key().len());
        assert_eq!(Pairing::parse(&ca.key()).unwrap().fingerprint, None);
        assert!(Pairing::parse("wss://pi:7878/ws").unwrap_err().contains("serafima:"));
        assert!(Pairing::parse("serafima:%%%").unwrap_err().contains("повреждён"));
        let body = Pairing {
            role: Some(KeyRole::Body),
            ..p.clone()
        };
        assert!(
            String::from_utf8(URL_SAFE_NO_PAD.decode(&body.key()[PREFIX.len()..]).unwrap())
                .unwrap()
                .contains(r#""role":"body""#)
        );
        assert_eq!(Pairing::parse(&body.key()).unwrap(), body);
    }
}

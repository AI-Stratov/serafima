use serafima_text_driver_harness::text::config::TextConfig;
use std::path::PathBuf;

const FINGERPRINT_HEX: &str = "3d68b244a2e9c0b8f1d6a5e4c3b2a1908f7e6d5c4b3a29180f7e6d5c4b3a2918";

struct ConfigDir {
    root: PathBuf,
}

impl ConfigDir {
    fn new(name: &str) -> ConfigDir {
        let root = std::env::temp_dir().join(format!("d3a-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        ConfigDir { root }
    }

    fn config(&self, body: &str) -> PathBuf {
        let path = self.root.join("text-config.json");
        std::fs::write(&path, body).unwrap();
        path
    }

    fn config_with(&self, fingerprint: &str) -> PathBuf {
        self.config(&format!(
            r#"{{"server_id":"fixture_server","url":"wss://pi.local:8443/text/v1/ws","fingerprint":"{fingerprint}","token_file":"{}/token.txt","data_dir":"{}/outbox"}}"#,
            self.root.display(),
            self.root.display(),
        ))
    }
}

impl Drop for ConfigDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

#[test]
fn valid_config_loads_wss_pin_and_token() {
    let dir = ConfigDir::new("config-valid");
    let path = dir.config_with(FINGERPRINT_HEX);
    let config = TextConfig::load(&path).unwrap();
    assert_eq!(config.server_id, "fixture_server");
    assert_eq!(config.url, "wss://pi.local:8443/text/v1/ws");
    assert_eq!(config.fingerprint, FINGERPRINT_HEX);
    assert_eq!(config.data_dir, PathBuf::from(format!("{}/outbox", dir.root.display())));

    std::fs::write(dir.root.join("token.txt"), "  tok-1 \n").unwrap();
    assert_eq!(config.read_token().unwrap(), "tok-1");
    assert_eq!(
        config.protocol,
        serafima_text_driver_harness::text::wire::TextProtocol::V1
    );
}

#[test]
fn protocol_is_single_configured_version_without_fallback() {
    let dir = ConfigDir::new("config-protocol");
    let path = dir.config_with(FINGERPRINT_HEX);
    let mut value: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    value["text_protocol"] = serde_json::json!("serafima.text.v2");
    let path = dir.config(&value.to_string());
    assert_eq!(
        TextConfig::load(&path).unwrap().protocol,
        serafima_text_driver_harness::text::wire::TextProtocol::V2
    );
    value["text_protocol"] = serde_json::json!("serafima.text.v3");
    assert_eq!(
        TextConfig::load(&dir.config(&value.to_string())).unwrap().protocol,
        serafima_text_driver_harness::text::wire::TextProtocol::V3
    );
    value["text_protocol"] = serde_json::json!("serafima.text.v4");
    assert!(TextConfig::load(&dir.config(&value.to_string())).is_err());
}

#[test]
fn fingerprint_accepts_settings_colon_format() {
    let dir = ConfigDir::new("config-colons");
    let paired: String = FINGERPRINT_HEX
        .as_bytes()
        .chunks(2)
        .map(|chunk| format!(":{}{}", chunk[0] as char, chunk[1] as char))
        .collect();
    let path = dir.config_with(&paired[1..]);
    TextConfig::load(&path).unwrap();
}

#[test]
fn strict_config_rejects_bad_shapes() {
    let dir = ConfigDir::new("config-strict");
    let reject = |body: &str, why: &str| {
        let path = dir.config(body);
        assert!(TextConfig::load(&path).is_err(), "ожидается отказ: {why}");
    };

    reject(
        r#"{"server_id":"s","url":"wss://x","fingerprint":"","token_file":"t","data_dir":"d"}"#,
        "пустой fingerprint",
    );
    reject(
        r#"{"server_id":"","url":"wss://x","fingerprint":"aa","token_file":"t","data_dir":"d"}"#,
        "пустой server_id",
    );
    reject(
        r#"{"server_id":true,"url":"wss://x","fingerprint":"aa","token_file":"t","data_dir":"d"}"#,
        "bool вместо строки",
    );
    reject(
        r#"{"server_id":"s","url":"https://x","fingerprint":"aa","token_file":"t","data_dir":"d"}"#,
        "не wss",
    );
    reject(
        r#"{"server_id":"s","url":"wss://x","fingerprint":"AB:CD","token_file":"t","data_dir":"d"}"#,
        "короткий отпечаток",
    );
    reject(
        r#"{"server_id":"s","url":"wss://x","fingerprint":"aa","token_file":"t"}"#,
        "нет поля data_dir",
    );
    reject(
        r#"{"server_id":"s","url":"wss://x","fingerprint":"aa","token_file":"t","data_dir":"d","extra":1}"#,
        "неизвестное поле",
    );
}

#[test]
fn unreadable_token_is_refused() {
    let dir = ConfigDir::new("config-token");
    let path = dir.config_with(FINGERPRINT_HEX);
    let config = TextConfig::load(&path).unwrap();
    assert!(config.read_token().is_err(), "токена нет - connect отклоняется");
}

use serde::Deserialize;
use serde_json::Value;

use crate::text::wire::{Hello, TextProtocol};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DirectoryFrame {
    provider_instance_id: String,
    resource_revision: String,
    hello: Value,
}

pub(crate) struct Directory {
    pub provider_instance_id: String,
    pub resource_revision: u64,
    pub hello: Hello,
}

pub(crate) fn parse(
    value: Value,
    server_id: &str,
    protocol: TextProtocol,
    expected_provider: Option<&str>,
) -> Result<Directory, String> {
    let frame: DirectoryFrame = serde_json::from_value(value).map_err(|_| "Некорректный каталог разговоров")?;
    let provider = &frame.provider_instance_id;
    let valid_provider = !provider.is_empty()
        && provider.len() <= 64
        && provider
            .bytes()
            .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-' || byte == b'_')
        && provider.as_bytes()[0].is_ascii_alphanumeric();
    let revision = frame.resource_revision.strip_prefix("ws").unwrap_or_default();
    if !valid_provider
        || expected_provider.is_some_and(|expected| expected != provider)
        || revision.starts_with('0')
        || revision.is_empty()
        || !revision.bytes().all(|byte| byte.is_ascii_digit())
        || revision.parse::<u64>().is_err()
    {
        return Err("Каталог разговоров относится к другому подключению".into());
    }
    let hello = Hello::parse_with_protocol(
        &serde_json::to_string(&frame.hello).map_err(|_| "Некорректный каталог разговоров")?,
        server_id,
        protocol,
    )?;
    if hello.conversations.iter().any(|conversation| {
        let id = conversation.conversation_id.as_bytes();
        id.is_empty()
            || id.len() > 64
            || !id[0].is_ascii_alphanumeric()
            || !id
                .iter()
                .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || *byte == b'-' || *byte == b'_')
    }) {
        return Err("Некорректный разговор в каталоге".into());
    }
    Ok(Directory {
        provider_instance_id: frame.provider_instance_id,
        resource_revision: revision
            .parse()
            .map_err(|_| "Некорректная версия каталога разговоров")?,
        hello,
    })
}

pub(crate) async fn read(
    actor: &super::transport::ActorHandle,
    server_id: &str,
    protocol: TextProtocol,
    expected_provider: Option<&str>,
) -> Result<Directory, String> {
    let (respond, reply) = tokio::sync::oneshot::channel();
    actor
        .commands
        .send(super::transport::ActorCommand::Rpc {
            group: "text-directory".into(),
            op: "text.directory".into(),
            input: serde_json::json!({}),
            respond,
            write_signal: None,
        })
        .await
        .map_err(|_| "Подключение закрыто")?;
    let value = reply
        .await
        .map_err(|_| "Ответ каталога разговоров потерян")?
        .map_err(|_| "Каталог разговоров недоступен")?;
    parse(value, server_id, protocol, expected_provider)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn frame() -> Value {
        json!({
            "provider_instance_id": "assistant",
            "resource_revision": "ws3",
            "hello": {
                "type": "hello", "protocol": "serafima.text.v2", "server_id": "srv",
                "conversations": [{"conversation_id":"first", "title":"Сима"}, {"conversation_id":"old", "title":"Архив"}],
                "default_conversation_id":"first",
            },
        })
    }

    #[test]
    fn refresh_requires_bound_server_protocol_and_provider() {
        let good = parse(frame(), "srv", TextProtocol::V2, Some("assistant")).unwrap();
        assert_eq!(good.hello.conversations.len(), 2);
        assert_eq!(good.provider_instance_id, "assistant");
        assert!(parse(frame(), "other", TextProtocol::V2, None).is_err());
        assert!(parse(frame(), "srv", TextProtocol::V1, None).is_err());
        assert!(parse(frame(), "srv", TextProtocol::V2, Some("other")).is_err());
    }

    #[test]
    fn unknown_fields_duplicate_or_unpublished_default_are_refused() {
        let mut value = frame();
        value["project_id"] = json!("valid-project");
        assert!(parse(value, "srv", TextProtocol::V2, None).is_err());
        let mut value = frame();
        value["hello"]["default_conversation_id"] = json!("guessed");
        assert!(parse(value, "srv", TextProtocol::V2, None).is_err());
        let mut value = frame();
        value["hello"]["conversations"][1] = value["hello"]["conversations"][0].clone();
        assert!(parse(value, "srv", TextProtocol::V2, None).is_err());
        let mut value = frame();
        value["resource_revision"] = json!("ws0");
        assert!(parse(value, "srv", TextProtocol::V2, None).is_err());
    }
}

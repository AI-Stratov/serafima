use serafima_text_driver_harness::text::wire::{self, Mode, Mutation};
use serde_json::json;

const GOLDEN_CANONICAL: &str = r#"{"mutation":{"conversation_id":"a","input_id":"input_1","mode":"queued","op":"submit","text":"Привет\nСима 🐈"},"server_id":"fixture_server"}"#;
const GOLDEN_UTF8_HEX: &str = "7b226d75746174696f6e223a7b22636f6e766572736174696f6e5f6964223a2261222c22696e7075745f6964223a22696e7075745f31222c226d6f6465223a22717565756564222c226f70223a227375626d6974222c2274657874223a22d09fd180d0b8d0b2d0b5d1825c6ed0a1d0b8d0bcd0b020f09f9088227d2c227365727665725f6964223a22666978747572655f736572766572227d";
const GOLDEN_SHA256: &str = "cae2b7e71465fee164957c9a19172791ecea1e75b1710e2fae526cd24e6096aa";
const GOLDEN_BYTES: usize = 153;

const HELLO: &str = r#"{"type":"hello","protocol":"serafima.text.v1","server_id":"fixture_server","conversations":[{"conversation_id":"a","title":"A"},{"conversation_id":"b","title":"B"}],"default_conversation_id":"a"}"#;

fn golden_submit() -> Mutation {
    Mutation::Submit {
        conversation_id: "a".into(),
        input_id: "input_1".into(),
        text: "Привет\nСима 🐈".into(),
        mode: Mode::Queued,
        target_turn_id: None,
        model_ref: None,
    }
}

fn parse_mutation(wire_json: &str) -> Result<Mutation, String> {
    let mut value: serde_json::Value = serde_json::from_str(wire_json).expect("вектор - JSON");
    value.as_object_mut().expect("вектор - объект").remove("request_id");
    let mutation: Mutation = serde_json::from_value(value).map_err(|e| e.to_string())?;
    mutation.validate()?;
    Ok(mutation)
}

#[test]
fn golden_outbox_hash_vector_is_byte_exact() {
    let bytes = wire::canonical_json(&json!({
        "mutation": golden_submit(),
        "server_id": "fixture_server",
    }));
    assert_eq!(bytes.len(), GOLDEN_BYTES);
    assert_eq!(String::from_utf8(bytes.clone()).unwrap(), GOLDEN_CANONICAL);
    let hex: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();
    assert_eq!(hex, GOLDEN_UTF8_HEX);
    assert_eq!(wire::intent_sha256("fixture_server", &golden_submit()), GOLDEN_SHA256);
}

#[test]
fn frozen_hello_parses_and_checks_expected_server_id() {
    let hello = wire::Hello::parse(HELLO, "fixture_server").unwrap();
    assert_eq!(hello.server_id, "fixture_server");
    assert_eq!(hello.conversations.len(), 2);
    assert_eq!(hello.default_conversation_id, "a");

    assert!(wire::Hello::parse(HELLO, "other_server").is_err());

    let wrong_protocol = HELLO.replace("serafima.text.v1", "serafima.text.v2");
    assert!(wire::Hello::parse(&wrong_protocol, "fixture_server").is_err());

    let unknown_field = HELLO.replace(
        r#""server_id":"fixture_server","#,
        r#""server_id":"fixture_server","extra":1,"#,
    );
    assert!(wire::Hello::parse(&unknown_field, "fixture_server").is_err());

    let boolean_conversation = HELLO.replace(r#""conversation_id":"a","#, r#""conversation_id":true,"#);
    assert!(wire::Hello::parse(&boolean_conversation, "fixture_server").is_err());

    let default_outside = HELLO.replace(r#""default_conversation_id":"a""#, r#""default_conversation_id":"c""#);
    assert!(wire::Hello::parse(&default_outside, "fixture_server").is_err());
}

#[test]
fn response_strict_ok_error_and_rejects() {
    let ok = wire::Response::parse(r#"{"request_id":"req_1","ok":true,"result":{"turn_id":"t1"}}"#).unwrap();
    assert_eq!(
        ok,
        wire::Response::Ok {
            request_id: "req_1".into(),
            result: json!({"turn_id": "t1"}),
        }
    );
    let error =
        wire::Response::parse(r#"{"request_id":"req_2","ok":false,"error":{"code":"bad_request","message":"нет"}}"#)
            .unwrap();
    assert_eq!(
        error,
        wire::Response::Err {
            request_id: "req_2".into(),
            code: "bad_request".into(),
            message: "нет".into(),
        }
    );

    assert!(wire::Response::parse(r#"{"request_id":"req_3","ok":1,"result":{}}"#).is_err());
    assert!(wire::Response::parse(r#"{"request_id":"req_4","ok":true,"result":{},"extra":1}"#).is_err());
    assert!(
        wire::Response::parse(r#"{"request_id":"req_5","ok":false,"error":{"code":"x","message":"y","extra":1}}"#)
            .is_err()
    );
    assert!(wire::Response::parse(r#"{"request_id":"req_6","ok":true,"result":[]}"#).is_err());
    assert!(wire::Response::parse(r#"{"request_id":"","ok":true,"result":{}}"#).is_err());
}

#[test]
fn invalid_requests_from_frozen_vectors_reject_before_assistant() {
    let queued_null = parse_mutation(
        r#"{"request_id":"req_1","op":"submit","conversation_id":"a","input_id":"input_1","text":"Привет\nСима 🐈","mode":"queued","target_turn_id":null}"#,
    );
    assert!(queued_null.is_err(), "queued с target_turn_id:null отклоняется");

    let interrupt_missing = parse_mutation(
        r#"{"request_id":"req_1","op":"submit","conversation_id":"a","input_id":"input_1","text":"Привет\nСима 🐈","mode":"interrupt"}"#,
    );
    assert!(interrupt_missing.is_err(), "interrupt без цели отклоняется");

    let reply_to = parse_mutation(
        r#"{"request_id":"req_1","op":"submit","conversation_id":"a","input_id":"input_1","text":"Привет\nСима 🐈","mode":"queued","reply_to":{"route":"other","destination":"b"}}"#,
    );
    assert!(reply_to.is_err(), "неизвестное поле отклоняется");

    let boolean_conversation = parse_mutation(
        r#"{"request_id":"req_1","op":"submit","conversation_id":true,"input_id":"input_1","text":"Привет\nСима 🐈","mode":"queued"}"#,
    );
    assert!(boolean_conversation.is_err(), "bool вместо строки отклоняется");

    let bool_limit =
        parse_mutation(r#"{"request_id":"req_3","op":"history","conversation_id":"a","before_seq":null,"limit":true}"#);
    assert!(bool_limit.is_err(), "limit=true отклоняется");
}

#[test]
fn wire_request_adds_request_id_over_mutation() {
    let frame = golden_submit().to_wire_request("req_1").unwrap();
    let value: serde_json::Value = serde_json::from_str(&frame).unwrap();
    assert_eq!(value["request_id"], "req_1");
    assert_eq!(value["op"], "submit");
    assert_eq!(value["conversation_id"], "a");
    assert_eq!(value["text"], "Привет\nСима 🐈");
    assert!(value.get("target_turn_id").is_none());

    let interrupt = Mutation::Submit {
        conversation_id: "a".into(),
        input_id: "input_1".into(),
        text: "стоп".into(),
        mode: Mode::Interrupt,
        target_turn_id: Some("turn_a1".into()),
        model_ref: None,
    };
    interrupt.validate().unwrap();
    let frame: serde_json::Value = serde_json::from_str(&interrupt.to_wire_request("req_2").unwrap()).unwrap();
    assert_eq!(frame["target_turn_id"], "turn_a1");
}

fn entry(trigger: serde_json::Value) -> serde_json::Value {
    json!({
        "conversation_id": "a", "turn_id": "turn_1", "accepted_seq": 2,
        "execution_seq": 2, "state": "answered", "cancel_requested": false,
        "trigger": trigger,
        "reply": {"reply_id": "reply_1", "text": "Готово", "handoff": "accepted"},
        "error": null,
    })
}

#[test]
fn work_result_keeps_its_opaque_ref_and_event_identity() {
    let reference = r#"{"result_id":"result_1","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","work_ref":{"provider_instance_id":"work","work_id":"work_1"}}"#;
    let value = entry(json!({
        "kind": "work_result", "event_id": "work:work_1:result_1",
        "accepted_result_ref": reference, "goal": "Проверить репозиторий 🐈",
    }));
    let parsed = wire::parse_get_result(&value).unwrap();
    assert_eq!(parsed.source_id, "work:work_1:result_1");
    assert_eq!(parsed.raw["trigger"]["accepted_result_ref"], reference);
    assert!(parsed.raw["trigger"].get("input_id").is_none());
    let (entries, cursor) = wire::parse_history_result(&json!({"entries": [value], "next_before_seq": null})).unwrap();
    assert_eq!(entries[0].raw, parsed.raw);
    assert_eq!(cursor, None);
}

#[test]
fn trigger_rejects_cross_kind_fields_and_incomplete_payloads() {
    for trigger in [
        json!({"kind": "user_input", "input_id": "input_1"}),
        json!({"kind": "user_input", "input_id": "input_1", "text": "Ввод", "event_id": "event_1"}),
        json!({"kind": "work_result", "event_id": "event_1", "goal": "Проверка"}),
        json!({"kind": "work_result", "event_id": "event_1", "accepted_result_ref": {}, "goal": "Проверка"}),
        json!({"kind": "work_result", "event_id": "event_1", "accepted_result_ref": "ref", "goal": ""}),
        json!({"kind": "work_result", "event_id": "event_1", "accepted_result_ref": "ref", "goal": "Проверка", "input_id": "invented"}),
    ] {
        assert!(wire::parse_get_result(&entry(trigger.clone())).is_err(), "{trigger}");
    }
}

#[test]
fn shared_v2_vectors_are_opaque_bounded_and_strictly_versioned() {
    let vectors: serde_json::Value = serde_json::from_str(include_str!(
        "../../../../platform/sdk/packages/plugin-sdk/tests/fixtures/text-v2-vectors.json"
    ))
    .unwrap();
    for case in vectors["cases"].as_array().unwrap() {
        let value = entry(case["trigger"].clone());
        assert_eq!(
            wire::parse_get_result_with_protocol(&value, wire::TextProtocol::V2).is_ok(),
            case["valid"].as_bool().unwrap(),
            "{}",
            case["id"]
        );
        if case["trigger"]["kind"] == "programmatic" {
            assert!(wire::parse_get_result(&value).is_err());
        }
    }
    let v2 = HELLO.replace("serafima.text.v1", "serafima.text.v2");
    assert!(wire::Hello::parse_with_protocol(&v2, "fixture_server", wire::TextProtocol::V2).is_ok());
    assert!(wire::Hello::parse_with_protocol(&v2, "wrong", wire::TextProtocol::V2).is_err());
    assert!(wire::Hello::parse_with_protocol(HELLO, "fixture_server", wire::TextProtocol::V2).is_err());
    assert!(wire::Hello::parse(&v2, "fixture_server").is_err());
}

#[test]
fn v2_payload_limits_cover_bytes_depth_and_cross_kind_fields() {
    let trigger = json!({"kind":"programmatic","event_id":"opaque:event","source_ref":"opaque:source","event_kind":"future.v7","payload":{"x":"x".repeat(65535)}});
    assert!(wire::parse_get_result_with_protocol(&entry(trigger.clone()), wire::TextProtocol::V2).is_ok());
    let mut oversize = trigger.clone();
    oversize["payload"]["x"] = json!("x".repeat(65536));
    assert!(wire::parse_get_result_with_protocol(&entry(oversize), wire::TextProtocol::V2).is_err());
    let mut deep = trigger.clone();
    let mut payload = json!({});
    for _ in 0..17 {
        payload = json!({"nested":payload});
    }
    deep["payload"] = payload;
    assert!(wire::parse_get_result_with_protocol(&entry(deep), wire::TextProtocol::V2).is_err());
    let mut unicode = trigger;
    unicode["event_kind"] = json!("я".repeat(129));
    assert!(wire::parse_get_result_with_protocol(&entry(unicode), wire::TextProtocol::V2).is_err());
}

#[test]
fn v2_payload_counts_aggregate_string_bytes_and_all_values() {
    let trigger = json!({"kind":"programmatic","event_id":"event","source_ref":"ref","event_kind":"future","payload":{"x":vec![serde_json::Value::Null;4094]}});
    assert!(wire::parse_get_result_with_protocol(&entry(trigger.clone()), wire::TextProtocol::V2).is_ok());
    let mut nodes = trigger.clone();
    nodes["payload"]["x"]
        .as_array_mut()
        .unwrap()
        .push(serde_json::Value::Null);
    assert!(wire::parse_get_result_with_protocol(&entry(nodes), wire::TextProtocol::V2).is_err());
    let mut strings = trigger;
    strings["payload"] = json!({"🐈":"я".repeat(32766)});
    assert!(wire::parse_get_result_with_protocol(&entry(strings.clone()), wire::TextProtocol::V2).is_ok());
    strings["payload"] = json!({"🐈":format!("{}x", "я".repeat(32766))});
    assert!(wire::parse_get_result_with_protocol(&entry(strings), wire::TextProtocol::V2).is_err());
}

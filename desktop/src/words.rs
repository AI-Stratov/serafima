use serde_json::{Map, Value};

const FILE: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/front/src/words.json");

fn server() -> Value {
    serafima_protocol::words::ALL
        .iter()
        .map(|(group, table)| {
            let words = table
                .iter()
                .map(|(k, w)| (k.to_string(), Value::from(*w)))
                .collect::<Map<_, _>>();
            (group.to_string(), Value::Object(words))
        })
        .collect::<Map<_, _>>()
        .into()
}

#[test]
fn client_words_are_the_server_words() {
    let want = server();
    if std::env::var("WORDS").as_deref() == Ok("write") {
        std::fs::write(FILE, serde_json::to_string_pretty(&want).unwrap() + "\n").unwrap();
    }
    let have: Value = serde_json::from_str(&std::fs::read_to_string(FILE).unwrap()).unwrap();
    assert!(
        have == want,
        "front/src/words.json разошёлся со словами сервера: WORDS=write cargo test words"
    );
}

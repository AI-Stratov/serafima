use super::*;

fn row(instance: &str, local: &str) -> Value {
    json!({
        "instance_id": instance, "local_id": local,
        "payload": {"title":"Выпуски", "group":"connections", "order":10, "renderer":"form.v0",
            "revision_field":"version", "query":{"id":"read_preferences"},
            "fields":[{"id":"channel","label":"Канал","type":"select","options":[{"value":"stable","label":"Стабильный"}]}],
            "actions":[{"id":"apply","title":"Применить","input_fields":["channel"],"command_ref":{"local_id":"update_channel"}}]
        }
    })
}

fn snapshot(rows: Vec<Value>) -> CatalogState {
    CatalogState {
        instance_ids: vec!["releases".into(), "second".into()],
        revision: "r1".into(),
        value: json!({"host_epoch":"e1","k_catalog":{"views":rows}}),
    }
}

fn selected() -> ConnectionRef {
    ConnectionRef {
        instance_id: "releases".into(),
        local_id: "preferences".into(),
        host_epoch: "e1".into(),
        catalog_revision: "r1".into(),
    }
}

#[test]
fn only_published_supported_forms_appear_with_instance_scoped_ids() {
    let mut other_group = row("second", "general");
    other_group["payload"]["group"] = json!("extensions");
    let mut credential = row("second", "account");
    credential["payload"]["fields"][0]["type"] = json!("password");
    let mut duplicate = row("second", "invalid");
    duplicate["payload"]["actions"][0]["input_fields"] = json!(["channel", "channel"]);
    let mut ambiguous = row("second", "ambiguous");
    ambiguous["payload"]["fields"][0]["options"] =
        json!([{"value":"stable","label":"A"},{"value":"stable","label":"B"}]);
    let mut empty = row("second", "empty");
    empty["payload"]["fields"][0]["options"] = json!([]);
    let mut first = row("second", "preferences");
    first["payload"]["order"] = json!(0);
    let catalog = snapshot(vec![
        row("releases", "preferences"),
        other_group,
        credential,
        duplicate,
        ambiguous,
        empty,
        first,
        row("absent", "settings"),
    ]);
    let connections = ConnectionsCatalog::from_snapshot(&catalog).unwrap();
    assert_eq!(connections.views.len(), 2);
    assert_eq!(connections.views[0].instance_id, "second");
    assert_eq!(connections.views[1].instance_id, "releases");
}

#[test]
fn a_form_reads_only_its_fields_and_executes_only_its_own_action_with_checked_inputs() {
    let catalog = snapshot(vec![row("releases", "preferences")]);
    let view = selected().resolve(&catalog).unwrap();
    let values = view
        .values(&json!({"channel":"stable","version":"s1","private_context":"hidden"}))
        .unwrap();
    assert_eq!(values, json!({"channel":"stable","version":"s1"}));
    assert!(view.values(&json!({"channel":"stable","version":""})).is_err());
    let args = |v: Value| v.as_object().unwrap().clone();
    assert_eq!(
        view.command("apply", &args(json!({"channel":"stable"}))).unwrap(),
        "update_channel"
    );
    assert!(
        view.command("update_channel", &args(json!({"channel":"stable"})))
            .is_err()
    );
    assert!(view.command("apply", &args(json!({}))).is_err());
    assert!(
        view.command("apply", &args(json!({"channel":"stable","hidden":"x"})))
            .is_err()
    );
    assert!(view.command("apply", &args(json!({"channel":25}))).is_err());
    assert!(view.command("apply", &args(json!({"channel":"undeclared"}))).is_err());
}

#[test]
fn selection_is_bound_to_both_catalog_revision_and_host_lifetime() {
    let snapshot = snapshot(vec![row("releases", "preferences")]);
    let mut reference = selected();
    for (epoch, revision) in [("e0", "r1"), ("e1", "r0")] {
        reference.host_epoch = epoch.into();
        reference.catalog_revision = revision.into();
        let result = reference.resolve(&snapshot);
        assert_eq!(result.err().unwrap().code, "stale_catalog");
    }
    let mut reference = selected();
    reference.instance_id = "second".into();
    assert_eq!(reference.resolve(&snapshot).err().unwrap().code, "unavailable");
}

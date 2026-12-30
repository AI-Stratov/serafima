use super::*;
use crate::ui::drafts::{Drafts, FILE_NAME};
use serde_json::{Value, json};
use std::path::PathBuf;

struct Fixture {
    dir: PathBuf,
    binding: Binding,
    policy: Policy,
    raw: String,
}

impl Fixture {
    fn new() -> Self {
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
        let dir = std::env::temp_dir().join(format!(
            "r6-transition-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        ));
        std::fs::create_dir(&dir).unwrap();
        let value = json!({"schema":"serafima.draft-policy/1","cohort":"surface-identity.v2","min_native_version":"0.1.1","client_profile_sha256":"a".repeat(64),"modules":[{"module_id":"assistant-ui","version":"0.1.3"},{"module_id":"workspace-ui","version":"0.1.2"}],"rules":[{"owner":{"source":"client","instance_id":"assistant_a"},"context_contract":"assistant.conversation.v1","legacy_surface":"","surface":"home","scope_prefix":"assistant:","scope_exact":null}],"cross_context":[{"owner":{"source":"client","instance_id":"assistant_a"},"source_context_contract":"ui.empty.v1","source_surfaces":["","assistant_panel"],"target_context_contract":"assistant.conversation.v1","target_surface":"home","scope_prefix":"assistant:","mode":"explicit_recovery"}]});
        let policy: Policy = serde_json::from_value(value.clone()).unwrap();
        policy.validate().unwrap();
        Self {
            dir,
            binding: Binding {
                server_id: "server-a".into(),
                certificate_pin: "A".repeat(64),
                profile_id: "profile-a".into(),
            },
            policy,
            raw: value.to_string(),
        }
    }
    fn seed(&self, entries: &[(&DraftKey, &str)]) -> Vec<u8> {
        let drafts = entries
            .iter()
            .map(|(key, text)| {
                (
                    key.canonical(),
                    DraftEntry {
                        value: json!({"text":text}),
                        draft_schema_version: "1-old".into(),
                    },
                )
            })
            .collect::<BTreeMap<_, _>>();
        let bytes = serde_json::to_vec_pretty(&Legacy { version: 1, drafts }).unwrap();
        std::fs::write(self.dir.join(FILE_NAME), &bytes).unwrap();
        bytes
    }
    fn open(&self) -> Drafts {
        Drafts::prepare_cohort(&self.dir, self.binding.clone(), &self.raw, &self.policy).unwrap()
    }
    fn list(&self, store: &Drafts) -> Value {
        store.recovery_list(&self.raw, &self.policy).unwrap()
    }
    fn input(&self, store: &Drafts, choice: Choice) -> RecoveryInput {
        let list = self.list(store);
        let item = list["items"]
            .as_array()
            .unwrap()
            .iter()
            .find(|item| item["outcome"] == "blocked")
            .unwrap();
        RecoveryInput {
            request_id: "owner-choice-1".into(),
            expected_store_sha256: list["store_sha256"].as_str().unwrap().into(),
            expected_policy_sha256: list["policy_sha256"].as_str().unwrap().into(),
            receipt_id: item["receipt_id"].as_str().unwrap().into(),
            choice,
            source_sha256: Some(item["sources"][0]["entry_sha256"].as_str().unwrap().into()),
            expected_target_sha256: None,
            acknowledge_unknown_issuer: true,
        }
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).unwrap();
    }
}
fn key(surface: &str, context: &str) -> DraftKey {
    DraftKey {
        owner: "client:assistant_a".into(),
        surface: format!("surface:{surface}"),
        context_contract: context.into(),
        scope_key: "assistant:issued-a".into(),
    }
}

#[test]
fn same_context_exact_value_archive_and_consumption_survive_delete_reopen() {
    let f = Fixture::new();
    let old = key("", "assistant.conversation.v1");
    let current = key("home", "assistant.conversation.v1");
    let raw = f.seed(&[(&old, "строка 1\nстрока 2 🐝")]);
    let mut store = f.open();
    assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), raw);
    assert_eq!(
        store.read_checked(&current).unwrap().unwrap().value["text"],
        "строка 1\nстрока 2 🐝"
    );
    store.commit_transition().unwrap();
    let disk = std::fs::read(f.dir.join(FILE_NAME)).unwrap();
    let state: State = serde_json::from_slice(&disk).unwrap();
    assert_eq!(
        base64::engine::general_purpose::STANDARD
            .decode(state.migration.unwrap().source_base64)
            .unwrap(),
        raw
    );
    assert_eq!(
        store.read_checked(&current).unwrap().unwrap().draft_schema_version,
        "1-old"
    );
    assert!(store.delete(&current).unwrap());
    let after = std::fs::read(f.dir.join(FILE_NAME)).unwrap();
    let mut reopened = f.open();
    reopened.commit_transition().unwrap();
    assert!(reopened.read_checked(&current).unwrap().is_none());
    assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), after);
    assert!(Drafts::open(&f.dir).is_err());
}

#[test]
fn canonical_wins_equal_duplicate_or_conflicting_archive() {
    for (legacy, outcome) in [("current", "duplicate"), ("old", "kept_current")] {
        let f = Fixture::new();
        let old = key("", "assistant.conversation.v1");
        let current = key("home", "assistant.conversation.v1");
        f.seed(&[(&old, legacy), (&current, "current")]);
        let store = f.open();
        assert_eq!(store.read_checked(&current).unwrap().unwrap().value["text"], "current");
        let list = f.list(&store);
        assert_eq!(list["items"][0]["outcome"], outcome);
        assert!(!list.to_string().contains("\"text\""));
        let source = list["items"][0]["sources"][0]["entry_sha256"].as_str().unwrap();
        assert_eq!(
            store
                .recovery_show(list["items"][0]["receipt_id"].as_str().unwrap(), source)
                .unwrap()
                .value["text"],
            legacy
        );
    }
}

#[test]
fn unknown_issuer_requires_explicit_exact_cas_recovery_not_cached_guess() {
    let f = Fixture::new();
    let old = key("", "ui.empty.v1");
    let current = key("home", "assistant.conversation.v1");
    let raw = f.seed(&[(&old, "only owner can choose")]);
    let mut store = f.open();
    assert!(store.read_checked(&current).is_err());
    assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), raw);
    let input = f.input(&store, Choice::Source);
    let mut missing_ack = input.clone();
    missing_ack.acknowledge_unknown_issuer = false;
    assert!(store.recover(&missing_ack, &f.raw, &f.policy).is_err());
    let mut stale = input.clone();
    stale.expected_store_sha256 = "b".repeat(64);
    assert!(
        store
            .recover(&stale, &f.raw, &f.policy)
            .unwrap_err()
            .contains("stale_revision")
    );
    assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), raw);
    let receipt = store.recover(&input, &f.raw, &f.policy).unwrap();
    assert_eq!(receipt.authority, "owner_recovery");
    assert_eq!(
        store.read_checked(&current).unwrap().unwrap().value["text"],
        "only owner can choose"
    );
    assert!(store.delete(&current).unwrap());
    let mut reopened = f.open();
    let before = std::fs::read(f.dir.join(FILE_NAME)).unwrap();
    assert_eq!(
        digest(&reopened.recover(&input, &f.raw, &f.policy).unwrap()).unwrap(),
        digest(&receipt).unwrap()
    );
    assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), before);
    assert!(reopened.read_checked(&current).unwrap().is_none());
    let mut conflict = input.clone();
    conflict.choice = Choice::Empty;
    conflict.source_sha256 = None;
    assert!(
        reopened
            .recover(&conflict, &f.raw, &f.policy)
            .unwrap_err()
            .contains("request_id_conflict")
    );
}

#[test]
fn ambiguous_sources_block_only_affected_scope_and_owner_selects_exact_source() {
    let f = Fixture::new();
    let first = key("", "ui.empty.v1");
    let second = key("assistant_panel", "ui.empty.v1");
    let current = key("home", "assistant.conversation.v1");
    let mut unrelated = current.clone();
    unrelated.owner = "client:another".into();
    f.seed(&[(&first, "first"), (&second, "second"), (&unrelated, "unrelated")]);
    let mut store = f.open();
    assert!(store.read_checked(&current).is_err());
    assert_eq!(
        store.read_checked(&unrelated).unwrap().unwrap().value["text"],
        "unrelated"
    );
    let input = f.input(&store, Choice::Source);
    let chosen = store
        .recovery_show(&input.receipt_id, input.source_sha256.as_deref().unwrap())
        .unwrap();
    store.recover(&input, &f.raw, &f.policy).unwrap();
    assert_eq!(store.read_checked(&current).unwrap().unwrap(), &chosen);
}

#[cfg(unix)]
#[test]
fn foreign_binding_corruption_duplicates_and_symlink_never_write() {
    use std::os::unix::fs::symlink;
    let f = Fixture::new();
    let old = key("", "assistant.conversation.v1");
    f.seed(&[(&old, "preserve")]);
    let mut store = f.open();
    store.commit_transition().unwrap();
    let before = std::fs::read(f.dir.join(FILE_NAME)).unwrap();
    for field in ["server", "pin", "profile"] {
        let mut binding = f.binding.clone();
        match field {
            "server" => binding.server_id = "other".into(),
            "pin" => binding.certificate_pin = "B".repeat(64),
            _ => binding.profile_id = "other".into(),
        }
        assert!(Drafts::prepare_cohort(&f.dir, binding, &f.raw, &f.policy).is_err());
        assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), before);
    }
    let path = f.dir.join(FILE_NAME);
    let mut state: Value = serde_json::from_slice(&before).unwrap();
    state["migration"]["receipts"]
        .as_object_mut()
        .unwrap()
        .values_mut()
        .next()
        .unwrap()["target_key"] =
        json!("client:foreign\u{1f}surface:home\u{1f}assistant.conversation.v1\u{1f}assistant:issued-a");
    std::fs::write(&path, state.to_string()).unwrap();
    assert!(Drafts::validate_readonly(&f.dir).is_err());
    for bad in [
        r#"{"version":1,"drafts":{},"drafts":{}}"#,
        r#"{"version":1,"drafts":{"x":{"value":{"text":"a","text":"b"},"draft_schema_version":"1"}}}"#,
        r#"{"version":9,"drafts":{}}"#,
    ] {
        std::fs::write(&path, bad).unwrap();
        assert!(Drafts::prepare_cohort(&f.dir, f.binding.clone(), &f.raw, &f.policy).is_err());
        assert_eq!(std::fs::read_to_string(&path).unwrap(), bad);
    }
    std::fs::remove_file(&path).unwrap();
    let protected = f.dir.join("protected");
    std::fs::write(&protected, &before).unwrap();
    symlink(&protected, &path).unwrap();
    assert!(Drafts::validate_readonly(&f.dir).is_err());
    assert_eq!(std::fs::read(&protected).unwrap(), before);
}

#[cfg(unix)]
#[test]
fn startup_preflight_rejects_foreign_or_corrupt_text_before_any_migration_write() {
    use crate::ui::{config::UiConfig, controller::Controller};
    use std::os::unix::fs::PermissionsExt;
    for fault in [
        "foreign_owner",
        "foreign_command",
        "unsupported",
        "cache",
        "symlink",
        "journal_symlink",
        "journal_tmp",
        "outbox_tmp",
        "cache_tmp",
        "draft_tmp",
    ] {
        let mut f = Fixture::new();
        let profile = r#"{"client_instances":[{"instance_id":"assistant_a","bindings":{}}]}"#;
        f.policy.client_profile_sha256 = sha256(profile.as_bytes());
        f.raw = serde_json::to_string(&f.policy).unwrap();
        let old = key("", "assistant.conversation.v1");
        let before = f.seed(&[(&old, "must remain v1")]);
        std::fs::set_permissions(f.dir.join(FILE_NAME), std::fs::Permissions::from_mode(0o640)).unwrap();
        let text = f.dir.join("text");
        std::fs::create_dir(&text).unwrap();
        let outbox = text.join("text-outbox.json");
        match fault {
            "foreign_owner" => std::fs::write(&outbox,json!({"version":2,"last_local_seq":0,"commands":[],"owner":{"server_id":"foreign","certificate_pin":"A".repeat(64),"provider_instance_id":"assistant"}}).to_string()).unwrap(),
            "unsupported" => std::fs::write(&outbox,b"{\"version\":9,\"last_local_seq\":0,\"commands\":[]}").unwrap(),
            "cache" => std::fs::write(text.join("known-directory.json"),b"{}").unwrap(),
            "symlink" => std::os::unix::fs::symlink(f.dir.join(FILE_NAME),&outbox).unwrap(),
            "journal_symlink" => {
                let protected=f.dir.join("protected-journal");std::fs::write(&protected,b"{\"version\":1,\"records\":[]}").unwrap();
                std::os::unix::fs::symlink(&protected,f.dir.join(crate::ui::journal::FILE_NAME)).unwrap();
            },
            "journal_tmp" | "outbox_tmp" | "cache_tmp" | "draft_tmp" => {
                let protected=f.dir.join("protected-temporary");std::fs::write(&protected,b"protected").unwrap();
                let target=match fault {"journal_tmp"=>f.dir.join(format!(".{}_tmp",crate::ui::journal::FILE_NAME)),"outbox_tmp"=>text.join(".text-outbox.json_tmp"),"cache_tmp"=>text.join(".known-directory.json_tmp"),_=>f.dir.join(".drafts.json_tmp")};
                std::os::unix::fs::symlink(protected,target).unwrap();
            },
            _ => {
                let mut store=crate::text::store::Store::open(&text).unwrap();
                store.append("foreign", crate::text::wire::Mutation::Submit {conversation_id:"main".into(),input_id:"original-input".into(),text:"unchanged pending input".into(),mode:crate::text::wire::Mode::Queued,target_turn_id:None,model_ref:None}).unwrap();
            },
        }
        let config = UiConfig {
            server_id: "server-a".into(),
            url: "wss://127.0.0.1:1/ui/v1/ws".into(),
            fingerprint: "A".repeat(64),
            token_file: f.dir.join("nonexistent-token"),
            data_dir: f.dir.clone(),
            product_profile_id: "profile-a".into(),
            text_protocol: crate::text::wire::TextProtocol::V2,
        };
        let (lease, _) = crate::client_state::open_with_lease(&f.dir).unwrap();
        let outbox_before = std::fs::read(&outbox).ok();
        assert!(
            Controller::start_cohort(config, profile, lease, &f.raw).is_err(),
            "{fault}"
        );
        assert_eq!(std::fs::read(f.dir.join(FILE_NAME)).unwrap(), before, "{fault}");
        assert_eq!(
            std::fs::metadata(f.dir.join(FILE_NAME)).unwrap().permissions().mode() & 0o777,
            0o640
        );
        assert_eq!(std::fs::read(&outbox).ok(), outbox_before);
    }
}

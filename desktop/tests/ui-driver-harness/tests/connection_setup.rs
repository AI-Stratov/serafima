use std::fs;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serafima_ui_driver_harness::onboarding::{Bootstrap, ConfigureInput, ConnectionPolicy, Descriptor};
use serde_json::{Value, json};
use tokio::sync::Notify;
use tokio_rustls::TlsAcceptor;
use tokio_tungstenite::tungstenite::handshake::server::{ErrorResponse, Request, Response};
use tokio_tungstenite::tungstenite::protocol::Message;

static NEXT_TEST: AtomicU64 = AtomicU64::new(0);
const TOKEN: &str = "first-run-only-synthetic-secret";
const PROFILE: &str = r#"{"client_instances":[{"instance_id":"cabinet_a","bindings":{"gitlab":{"endpoint":"primary","instance_id":"gitlab"}}}]}"#;
const OPTIONAL_PROFILE: &str = r#"{"client_instances":[{"instance_id":"cabinet_a","module_id":"cabinet-ui","bindings":{"gitlab":{"endpoint":"primary","instance_id":"gitlab"}}},{"instance_id":"workspace_a","module_id":"workspace-ui","bindings":{"workspace":{"endpoint":"primary","instance_id":"workspace"},"availability":{"endpoint":"primary","instance_id":"ui_gateway"}}}]}"#;

fn optional_policy(profile: &str) -> Value {
    let hash=ring::digest::digest(&ring::digest::SHA256,profile.as_bytes()).as_ref().iter().map(|byte|format!("{byte:02x}")).collect::<String>();
    json!({"schema":"serafima.remote-connection-policy/1","client_profile_sha256":hash,"optional_availability_bindings":[{"client_instance_id":"workspace_a","binding":"availability","instance_id":"ui_gateway"}]})
}

#[tokio::test]
async fn sealed_optional_availability_admits_old_and_new_catalog_without_skipping_required_instances() {
    for mode in ["availability-old","availability-new","availability-missing-required"] {
        let root=Directory::new();
        let policy=ConnectionPolicy::parse(&optional_policy(OPTIONAL_PROFILE).to_string(),OPTIONAL_PROFILE).unwrap();
        let setup=Bootstrap::new_with_policy(root.0.join("remote.json"),"assistant",OPTIONAL_PROFILE,&policy).unwrap();
        let peer=Peer::start(mode,None).await;
        let result=setup.configure(peer.input(TOKEN)).await;
        peer.stop().await;
        if mode=="availability-missing-required" {assert_eq!(result.unwrap_err().code,"unsupported_server");assert!(!root.0.join("remote.json").exists());}
        else {assert_eq!(result.unwrap(),json!({"status":"saved","restart_required":true}));assert_eq!(setup.status()["state"],"ready");}
    }
    let root=Directory::new();let peer=Peer::start("availability-old",None).await;
    let strict=Bootstrap::new(root.0.join("remote.json"),"assistant",OPTIONAL_PROFILE).unwrap();
    assert_eq!(strict.configure(peer.input(TOKEN)).await.unwrap_err().code,"unsupported_server");peer.stop().await;
    let shared_target=OPTIONAL_PROFILE.replace("\"instance_id\":\"workspace\"", "\"instance_id\":\"ui_gateway\"");
    let policy=ConnectionPolicy::parse(&optional_policy(&shared_target).to_string(),&shared_target).unwrap();
    let root=Directory::new();let peer=Peer::start("availability-old",None).await;
    let setup=Bootstrap::new_with_policy(root.0.join("remote.json"),"assistant",&shared_target,&policy).unwrap();
    assert_eq!(setup.configure(peer.input(TOKEN)).await.unwrap_err().code,"unsupported_server");peer.stop().await;
}

#[test]
fn optional_policy_is_exact_declared_availability_not_a_dynamic_authority_list() {
    for fault in ["alias","owner","target","hash","duplicate","unknown_field"] {
        let mut policy=optional_policy(OPTIONAL_PROFILE);
        match fault {
            "alias"=>policy["optional_availability_bindings"][0]["binding"]=json!("workspace"),
            "owner"=>policy["optional_availability_bindings"][0]["client_instance_id"]=json!("cabinet_a"),
            "target"=>policy["optional_availability_bindings"][0]["instance_id"]=json!("foreign"),
            "hash"=>policy["client_profile_sha256"]=json!("a".repeat(64)),
            "duplicate"=>{let row=policy["optional_availability_bindings"][0].clone();policy["optional_availability_bindings"].as_array_mut().unwrap().push(row);},
            _=>policy["allow_all"]=json!(true),
        }
        assert!(ConnectionPolicy::parse(&policy.to_string(),OPTIONAL_PROFILE).is_err(),"{fault}");
    }
}

struct Directory(PathBuf);
impl Directory {
    fn new() -> Self {
        let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
            "connection-test-{}-{}",
            std::process::id(),
            NEXT_TEST.fetch_add(1, Ordering::Relaxed)
        ));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        Self(path)
    }
}
impl Drop for Directory {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

struct Peer {
    descriptor: Value,
    accepted: Arc<Notify>,
    release: Arc<Notify>,
    task: tokio::task::JoinHandle<()>,
    catalog_requests: Arc<AtomicU64>,
}
impl Peer {
    async fn start(mode: &'static str, raced_config: Option<PathBuf>) -> Self {
        serafima_ui_driver_harness::fake_gateway::init_crypto();
        let certified = rcgen::generate_simple_self_signed(vec!["localhost".into(), "127.0.0.1".into()]).unwrap();
        let fingerprint = serafima_protocol::pin::fingerprint(certified.cert.der().as_ref())
            .replace(':', "")
            .to_ascii_lowercase();
        let key = rustls::pki_types::PrivateKeyDer::Pkcs8(rustls::pki_types::PrivatePkcs8KeyDer::from(
            certified.signing_key.serialize_der(),
        ));
        let tls = rustls::ServerConfig::builder()
            .with_no_client_auth()
            .with_single_cert(vec![certified.cert.der().clone()], key)
            .unwrap();
        let acceptor = TlsAcceptor::from(Arc::new(tls));
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        let descriptor = json!({"schema":"serafima.remote-connection/1","server_id":"fixture-server","url":format!("wss://127.0.0.1:{port}/ui/v1/ws"),"fingerprint":fingerprint});
        let accepted = Arc::new(Notify::new());
        let release = Arc::new(Notify::new());
        let catalog_requests = Arc::new(AtomicU64::new(0));
        let task = tokio::spawn({
            let catalog_requests = catalog_requests.clone();
            let accepted = accepted.clone();
            let release = release.clone();
            async move {
                let (stream, _) = listener.accept().await.unwrap();
                let Ok(stream) = acceptor.accept(stream).await else {
                    return;
                };
                let callback = |request: &Request, mut response: Response| -> Result<Response, ErrorResponse> {
                    if request
                        .headers()
                        .get("authorization")
                        .and_then(|value| value.to_str().ok())
                        != Some(&format!("Bearer {TOKEN}"))
                    {
                        return Err(tokio_tungstenite::tungstenite::http::Response::builder()
                            .status(403)
                            .body(Some("denied".into()))
                            .unwrap());
                    }
                    response
                        .headers_mut()
                        .insert("Sec-WebSocket-Protocol", "serafima.ui.v1".parse().unwrap());
                    Ok(response)
                };
                let Ok(mut ws) = tokio_tungstenite::accept_hdr_async(stream, callback).await else {
                    return;
                };
                accepted.notify_one();
                if mode == "hold" {
                    release.notified().await;
                }
                if let Some(path) = raced_config {
                    fs::write(path, b"foreign-config-created-during-handshake").unwrap();
                }
                let mut hello = json!({"type":"hello","protocol":"serafima.ui.v1","server_id":if mode=="wrong-server" { TOKEN } else { "fixture-server" },"features":["catalog.v1","text.v2"],"text_hello":{"type":"hello","protocol":if mode=="old-text" {"serafima.text.v1"} else {"serafima.text.v2"},"server_id":"fixture-server","conversations":[{"conversation_id":"main","title":"Main"}],"default_conversation_id":"main"}});
                if mode == "text-v3" {
                    hello["features"] = json!(["catalog.v1", "text.v3"]);
                    hello["text_hello"]["protocol"] = json!("serafima.text.v3");
                }
                if mode.starts_with("catalog-only") {
                    hello["features"] = json!(["catalog.v1"]);
                    hello["text_hello"] = Value::Null;
                    if mode == "catalog-only-no-protocol" { hello["features"] = json!([]); }
                    if mode == "catalog-only-wrong-server" { hello["server_id"] = json!("foreign"); }
                    if mode == "catalog-only-malformed-text" { hello["text_hello"] = json!({"type":"hello"}); }
                }
                if ws.send(Message::Text(hello.to_string().into())).await.is_err() {
                    return;
                }
                while let Some(Ok(message)) = ws.next().await {
                    match message {
                        Message::Text(raw) => {
                            let request: Value = serde_json::from_str(&raw).unwrap();
                            assert_eq!(request["op"], "catalog.get");
                            catalog_requests.fetch_add(1, Ordering::SeqCst);
                            let instances=match mode {"missing-binding"|"catalog-only-missing-binding"=>json!([]),"availability-old"=>json!(["gitlab","workspace"]),"availability-new"=>json!(["gitlab","workspace","ui_gateway"]),"availability-missing-required"=>json!(["gitlab","ui_gateway"]),_=>json!(["gitlab"])};
                            let mut result = json!({"server_id":"fixture-server","catalog_revision":"r1","instance_ids":instances});
                            if mode == "catalog-only-bad-catalog" { result.as_object_mut().unwrap().remove("instance_ids"); }
                            if ws
                                .send(Message::Text(
                                    json!({"rpc_id":request["rpc_id"],"ok":true,"result":result})
                                        .to_string()
                                        .into(),
                                ))
                                .await
                                .is_err()
                            {
                                break;
                            }
                        }
                        Message::Close(_) => break,
                        _ => (),
                    }
                }
            }
        });
        Self {
            descriptor,
            accepted,
            release,
            task,
            catalog_requests,
        }
    }
    fn input(&self, token: &str) -> ConfigureInput {
        ConfigureInput {
            descriptor: self.descriptor.to_string(),
            token: token.into(),
        }
    }
    async fn stop(self) {
        tokio::time::timeout(Duration::from_secs(3), self.task)
            .await
            .unwrap()
            .unwrap();
    }
}

fn setup(root: &Path) -> Bootstrap {
    Bootstrap::new(root.join("remote.json"), "assistant", PROFILE).unwrap()
}

fn protocols_policy(profile: &str, protocols: Value) -> Value {
    let hash = ring::digest::digest(&ring::digest::SHA256, profile.as_bytes()).as_ref().iter().map(|byte| format!("{byte:02x}")).collect::<String>();
    json!({"schema":"serafima.remote-connection-policy/2","client_profile_sha256":hash,"optional_availability_bindings":[],"min_native_version":"0.1.2","required_protocols":protocols})
}

#[tokio::test]
async fn model_policy_keeps_v3_through_actual_tls_and_persist_without_v2_downgrade() {
    for mode in ["text-v3", "valid"] {
        let root = Directory::new();
        let mut raw = protocols_policy(PROFILE, json!(["serafima.text.v3"]));
        raw["min_native_version"] = json!("0.1.3");
        let policy = ConnectionPolicy::parse(&raw.to_string(), PROFILE).unwrap();
        let service = Bootstrap::new_with_policy(root.0.join("remote.json"), "assistant", PROFILE, &policy).unwrap();
        let peer = Peer::start(mode, None).await;
        let result = service.configure(peer.input(TOKEN)).await;
        peer.stop().await;
        if mode == "text-v3" {
            assert!(result.is_ok());
            let saved = serafima_ui_driver_harness::ui::config::UiConfig::load_for_product(&service.path, "assistant").unwrap();
            assert_eq!(saved.text_protocol, serafima_ui_driver_harness::text::wire::TextProtocol::V3);
        } else {
            assert_eq!(result.unwrap_err().code, "unsupported_server");
            assert!(!service.path.exists());
        }
    }
}

#[test]
fn protocol_policy_minimum_is_a_supported_version_range() {
    for (minimum, accepted) in [
        ("0.1.2", true), ("0.1.3", true), ("0.1.4", false),
        ("0.1.1", false), ("01.1.2", false), ("0.1.3-beta", false),
    ] {
        let mut raw = protocols_policy(PROFILE, json!([]));
        raw["min_native_version"] = json!(minimum);
        assert_eq!(ConnectionPolicy::parse(&raw.to_string(), PROFILE).is_ok(), accepted, "{minimum}");
    }
}

#[tokio::test]
async fn explicit_ui_only_policy_accepts_actual_catalog_only_tls() {
    for mode in ["catalog-only", "valid"] {
        let root = Directory::new();
        let policy = ConnectionPolicy::parse(&protocols_policy(PROFILE, json!([])).to_string(), PROFILE).unwrap();
        let service = Bootstrap::new_with_policy(root.0.join("remote.json"), "ui-base", PROFILE, &policy).unwrap();
        let peer = Peer::start(mode, None).await;
        assert_eq!(service.configure(peer.input(TOKEN)).await.unwrap(), json!({"status":"saved","restart_required":true}));
        assert_eq!(peer.catalog_requests.load(Ordering::SeqCst), 1);
        peer.stop().await;
        assert_eq!(service.status()["state"], "ready");
    }
}

#[tokio::test]
async fn empty_binding_ui_only_still_checks_real_catalog_and_protocol() {
    let profile = r#"{"client_instances":[{"instance_id":"only","bindings":{}}]}"#;
    for mode in ["catalog-only", "catalog-only-bad-catalog", "catalog-only-no-protocol"] {
        let root = Directory::new();
        let policy = ConnectionPolicy::parse(&protocols_policy(profile, json!([])).to_string(), profile).unwrap();
        let service = Bootstrap::new_with_policy(root.0.join("remote.json"), "ui-base", profile, &policy).unwrap();
        let peer = Peer::start(mode, None).await;
        let result = service.configure(peer.input(TOKEN)).await;
        if mode == "catalog-only" { assert!(result.is_ok()); }
        else { assert_eq!(result.unwrap_err().code, "unsupported_server"); assert!(!service.path.exists()); }
        assert_eq!(peer.catalog_requests.load(Ordering::SeqCst), if mode == "catalog-only-no-protocol" {0} else {1});
        peer.stop().await;
    }
}

#[tokio::test]
async fn ui_only_preserves_auth_pin_identity_and_required_binding_guards() {
    for mode in ["auth", "pin", "catalog-only-wrong-server", "catalog-only-missing-binding"] {
        let root = Directory::new();
        let policy = ConnectionPolicy::parse(&protocols_policy(PROFILE, json!([])).to_string(), PROFILE).unwrap();
        let service = Bootstrap::new_with_policy(root.0.join("remote.json"), "ui-base", PROFILE, &policy).unwrap();
        let peer = Peer::start(mode, None).await;
        let mut input = peer.input(if mode == "auth" { "incorrect-synthetic-key" } else {TOKEN});
        if mode == "pin" { let mut descriptor=peer.descriptor.clone();descriptor["fingerprint"]=json!("0".repeat(64));input.descriptor=descriptor.to_string(); }
        let error = service.configure(input).await.unwrap_err();
        assert_eq!(error.code, if matches!(mode,"auth"|"pin") {"connection_failed"} else {"unsupported_server"});
        assert!(!error.message.contains(TOKEN));
        assert!(!service.path.exists());
        peer.stop().await;
    }
}

#[tokio::test]
async fn default_v1_and_explicit_chat_require_text_hello_and_keep_chat_positive() {
    for kind in ["default", "v1", "v2"] {
        for mode in ["catalog-only", "catalog-only-malformed-text", "valid"] {
            let root = Directory::new();
            let service = if kind == "default" { setup(&root.0) } else {
                let mut raw=protocols_policy(PROFILE,json!(["serafima.text.v2"]));
                if kind=="v1" { raw=json!({"schema":"serafima.remote-connection-policy/1","client_profile_sha256":raw["client_profile_sha256"],"optional_availability_bindings":[]}); }
                let policy=ConnectionPolicy::parse(&raw.to_string(),PROFILE).unwrap();
                Bootstrap::new_with_policy(root.0.join("remote.json"),"assistant",PROFILE,&policy).unwrap()
            };
            let peer=Peer::start(mode,None).await;
            let result=service.configure(peer.input(TOKEN)).await;
            if mode=="valid" {assert!(result.is_ok());}
            else {assert_eq!(result.unwrap_err().code,"unsupported_server");assert!(!service.path.exists());}
            peer.stop().await;
        }
    }
}

#[test]
fn protocol_policy_is_closed_exact_and_cannot_downgrade_to_v1() {
    for fault in ["unknown_protocol","duplicate_protocol","null","wrong_type","minimum","hash","extra","v1_fields","missing","duplicate_json"] {
        let mut raw=protocols_policy(PROFILE,json!([]));
        match fault {
            "unknown_protocol"=>raw["required_protocols"]=json!(["serafima.text.v1"]),
            "duplicate_protocol"=>raw["required_protocols"]=json!(["serafima.text.v2","serafima.text.v2"]),
            "null"=>raw["required_protocols"]=Value::Null,
            "wrong_type"=>raw["required_protocols"]=json!(false),
            "minimum"=>raw["min_native_version"]=json!("0.1.1"),
            "hash"=>raw["client_profile_sha256"]=json!("0".repeat(64)),
            "extra"=>raw["allow_any"]=json!(true),
            "v1_fields"=>raw["schema"]=json!("serafima.remote-connection-policy/1"),
            "missing"=>{raw.as_object_mut().unwrap().remove("required_protocols");},
            _=>(),
        }
        let text=if fault=="duplicate_json" {raw.to_string().replacen('{',r#"{"required_protocols":[],"#,1)} else {raw.to_string()};
        assert!(serde_json::from_str::<Value>(&text).is_ok());
        assert!(ConnectionPolicy::parse(&text,PROFILE).is_err(),"{fault}");
    }
}

#[test]
fn descriptor_shared_closed_corpus() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../product/tests/fixtures/connection-corpus.json");
    let corpus: Value = serde_json::from_slice(&fs::read(path).unwrap()).unwrap();
    let cases = corpus["cases"].as_array().unwrap();
    assert!(cases.len() >= 40);
    for case in cases {
        let parsed = Descriptor::parse(case["raw"].as_str().unwrap());
        assert_eq!(parsed.is_ok(), case["accept"].as_bool().unwrap(), "{}", case["name"]);
        if let Ok(parsed) = parsed {
            assert_eq!(
                serde_json::to_value(parsed).unwrap(),
                case["canonical"],
                "{}",
                case["name"]
            );
        }
    }
}

#[tokio::test]
async fn real_tls_success_private_storage_and_no_overwrite() {
    let root = Directory::new();
    fs::set_permissions(&root.0, fs::Permissions::from_mode(0o755)).unwrap();
    let service = setup(&root.0);
    let peer = Peer::start("valid", None).await;
    assert_eq!(service.status()["state"], "setup_required");
    assert_eq!(
        service.configure(peer.input(TOKEN)).await.unwrap(),
        json!({"status":"saved","restart_required":true})
    );
    peer.stop().await;
    assert_eq!(service.status()["state"], "ready");
    let original = fs::read(&service.path).unwrap();
    let config: Value = serde_json::from_slice(&original).unwrap();
    let token_file = Path::new(config["token_file"].as_str().unwrap());
    assert_eq!(fs::read_to_string(token_file).unwrap(), TOKEN);
    assert_eq!(fs::metadata(token_file).unwrap().permissions().mode() & 0o777, 0o600);
    assert_eq!(
        fs::metadata(token_file.parent().unwrap()).unwrap().permissions().mode() & 0o777,
        0o700
    );
    assert_eq!(fs::metadata(&service.path).unwrap().permissions().mode() & 0o777, 0o600);
    let state_path = Path::new(config["data_dir"].as_str().unwrap());
    assert_eq!(fs::read_dir(state_path).unwrap().count(), 0);
    assert_eq!(fs::metadata(state_path).unwrap().permissions().mode() & 0o777, 0o700);
    assert_eq!(fs::metadata(&root.0).unwrap().permissions().mode() & 0o777, 0o755);
    let fake = ConfigureInput { descriptor: json!({"schema":"serafima.remote-connection/1","server_id":"other","url":"wss://127.0.0.1:9/ui/v1/ws","fingerprint":"a".repeat(64)}).to_string(), token:"other-secret".into() };
    assert_eq!(service.configure(fake).await.unwrap_err().code, "already_configured");
    assert_eq!(fs::read(&service.path).unwrap(), original);
    assert_eq!(fs::read_to_string(token_file).unwrap(), TOKEN);
}

#[tokio::test]
async fn auth_pin_hello_and_binding_failures_do_not_install_or_echo() {
    for mode in ["auth", "pin", "wrong-server", "old-text", "missing-binding"] {
        let root = Directory::new();
        let service = setup(&root.0);
        let peer = Peer::start(mode, None).await;
        let mut input = peer.input(if mode == "auth" { "wrong-token" } else { TOKEN });
        if mode == "pin" {
            let mut descriptor = peer.descriptor.clone();
            descriptor["fingerprint"] = json!("a".repeat(64));
            input.descriptor = descriptor.to_string();
        }
        let error = service.configure(input).await.unwrap_err();
        assert!(
            matches!(error.code.as_str(), "connection_failed" | "unsupported_server"),
            "{mode}"
        );
        assert!(!serde_json::to_string(&error).unwrap().contains(TOKEN));
        assert!(!service.path.exists());
        assert_eq!(fs::read_dir(&root.0).unwrap().count(), 1, "{mode}");
        peer.stop().await;
    }
}

#[tokio::test]
async fn late_foreign_config_and_concurrent_setup_preserve_existing_bytes() {
    let root = Directory::new();
    let service = Arc::new(setup(&root.0));
    let peer = Peer::start("hold", Some(service.path.clone())).await;
    let request = peer.input(TOKEN);
    let first = tokio::spawn({
        let service = service.clone();
        async move { service.configure(request).await }
    });
    tokio::time::timeout(Duration::from_secs(3), peer.accepted.notified())
        .await
        .unwrap();
    assert_eq!(
        service.configure(peer.input(TOKEN)).await.unwrap_err().code,
        "setup_busy"
    );
    peer.release.notify_one();
    assert_eq!(first.await.unwrap().unwrap_err().code, "already_configured");
    peer.stop().await;
    assert_eq!(
        fs::read(&service.path).unwrap(),
        b"foreign-config-created-during-handshake"
    );
    assert_eq!(fs::read_dir(&root.0).unwrap().count(), 2);
}

#[tokio::test]
async fn symlinks_invalid_existing_config_and_invalid_tokens_never_replace_data() {
    let root = Directory::new();
    let foreign = root.0.join("foreign");
    fs::write(&foreign, b"preserved-private-data").unwrap();
    let service = setup(&root.0);
    symlink(&foreign, &service.path).unwrap();
    assert_eq!(service.status()["state"], "blocked");
    let descriptor=json!({"schema":"serafima.remote-connection/1","server_id":"fixture","url":"wss://localhost/ui/v1/ws","fingerprint":"a".repeat(64)}).to_string();
    for token in ["", "bad\nvalue", "bad value", "ключ"] {
        let error = service
            .configure(ConfigureInput {
                descriptor: descriptor.clone(),
                token: token.into(),
            })
            .await
            .unwrap_err();
        assert_eq!(error.code, "bad_request");
    }
    assert_eq!(fs::read(&foreign).unwrap(), b"preserved-private-data");
    fs::remove_file(&service.path).unwrap();
    fs::write(&service.path, b"{broken").unwrap();
    assert_eq!(service.status()["state"], "blocked");
    assert_eq!(
        service
            .configure(ConfigureInput {
                descriptor,
                token: TOKEN.into()
            })
            .await
            .unwrap_err()
            .code,
        "already_configured"
    );
    assert_eq!(fs::read(&service.path).unwrap(), b"{broken");
    let link = root.0.join("linked");
    symlink(root.0.join("nonexistent"), &link).unwrap();
    let linked = Bootstrap::new(link.join("remote.json"), "assistant", PROFILE).unwrap();
    assert!(linked.configure(ConfigureInput{descriptor:json!({"schema":"serafima.remote-connection/1","server_id":"fixture","url":"wss://localhost/ui/v1/ws","fingerprint":"a".repeat(64)}).to_string(),token:TOKEN.into()}).await.is_err());
    assert!(!root.0.join("nonexistent").exists());
}

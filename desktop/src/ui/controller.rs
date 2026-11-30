use std::sync::{Arc, Mutex};

use serde_json::{Value, json};
use tokio::sync::{Mutex as AsyncMutex, broadcast, mpsc, oneshot};

use super::UiError;
use super::bindings::{BridgeCtx, CatalogState, ClientProfile, OwnerRef};
use super::config::UiConfig;
use super::drafts::{DraftKey, Drafts};
use super::journal::{self, Journal, Outcome, Record, RecoveryOutcome};
use super::preferences::{PreferenceKey, Preferences};
use super::transport::{
    ActorCommand, ActorHandle, CATALOG_MAX_BYTES, OP_CATALOG, OP_COMMAND, OP_DOCS, OP_QUERY, WriteSignal,
    unwrap_response,
};
use crate::client_state::{self, DirLock};

const PRODUCT_PROFILE: &str = include_str!("../../front/src/shell/product-profile.json");

fn draft_error(message: String) -> UiError {
    if message == "draft_recovery_required" {
        return UiError::new(
            "draft_recovery_required",
            "Нужен явный выбор сохранённого черновика при закрытом приложении",
        );
    }
    if serde_json::from_str::<Value>(&message).is_ok_and(|value| value["code"] == "draft_publication_unknown") {
        return UiError::new("draft_publication_unknown", message);
    }
    UiError::message(message)
}

#[derive(Debug, serde::Deserialize)]
pub struct DraftKeyWire {
    pub surface: SurfaceRef,
    pub context_contract: String,
    pub scope_key: String,
}

#[derive(Debug, serde::Deserialize)]
pub struct SurfaceRef {
    pub kind: String,
    pub local_id: String,
}

#[derive(Debug, serde::Deserialize)]
pub struct PreferenceKeyWire {
    pub surface: SurfaceRef,
    pub namespace: String,
}

pub struct Controller {
    config: UiConfig,

    _lease: Arc<DirLock>,
    actor: ActorHandle,
    catalog: AsyncMutex<Option<CatalogState>>,
    profile: ClientProfile,
    credentials: super::credential_v2::Policy,
    journal: Mutex<Journal>,
    drafts: Mutex<Drafts>,
    preferences: Mutex<Preferences>,

    text: crate::text::facade::Facade,

    text_events: broadcast::Sender<Value>,

    _text_shutdown: oneshot::Sender<()>,
}

impl Controller {
    pub fn start(config: UiConfig) -> Result<Controller, String> {
        Self::start_with_profile(config, PRODUCT_PROFILE)
    }

    pub fn start_with_profile(config: UiConfig, profile_json: &str) -> Result<Controller, String> {
        let (lease, _) = client_state::open_with_lease(&config.data_dir)?;
        Self::start_with(config, profile_json, lease)
    }

    pub fn start_with(config: UiConfig, profile_json: &str, lease: Arc<DirLock>) -> Result<Controller, String> {
        Self::start_prepared(config, profile_json, lease, None)
    }

    pub(crate) fn start_cohort(
        config: UiConfig,
        profile_json: &str,
        lease: Arc<DirLock>,
        policy_json: &str,
    ) -> Result<Controller, String> {
        let policy = super::draft_policy::Policy::parse(policy_json, profile_json)?;
        Self::start_prepared(config, profile_json, lease, Some((policy_json, policy)))
    }

    fn start_prepared(
        config: UiConfig,
        profile_json: &str,
        lease: Arc<DirLock>,
        policy: Option<(&str, super::draft_policy::Policy)>,
    ) -> Result<Controller, String> {
        if lease.path().parent() != Some(config.data_dir.as_path()) {
            return Err("Writer lease относится к другому каталогу состояния".into());
        }
        let data_dir = lease
            .path()
            .parent()
            .ok_or_else(|| "lease без каталога".to_string())?
            .to_path_buf();
        let profile = ClientProfile::parse(profile_json)?;

        Journal::validate_readonly(&data_dir)?;
        Drafts::validate_readonly(&data_dir)?;
        Preferences::validate_readonly(&data_dir)?;
        let store = Self::prepare_text(&config, policy.is_some())?;
        let mut drafts = match policy {
            Some((raw, policy)) => Drafts::prepare_cohort(
                &data_dir,
                super::draft_policy::Binding::from_config(&config),
                raw,
                &policy,
            )?,
            None => Drafts::open(&data_dir)?,
        };
        let journal = Mutex::new(Journal::open(&data_dir)?);
        drafts.commit_transition()?;
        let drafts = Mutex::new(drafts);
        let preferences = Mutex::new(Preferences::open(
            &data_dir,
            super::draft_policy::Binding::from_config(&config),
        )?);
        let actor = super::transport::spawn(config.clone());

        let rpc_actor = super::transport::ActorHandle {
            commands: actor.commands.clone(),
            connection: actor.connection.clone(),
        };
        let text = Self::start_text(&config, actor, store)?;
        Ok(Controller {
            config,
            _lease: lease,
            actor: rpc_actor,
            catalog: AsyncMutex::new(None),
            profile,
            credentials: super::credential_v2::Policy::default(),
            journal,
            drafts,
            preferences,
            text: text.facade,
            text_events: text.events,
            _text_shutdown: text.shutdown,
        })
    }

    fn text_config(config: &UiConfig) -> crate::text::config::TextConfig {
        crate::text::config::TextConfig {
            server_id: config.server_id.clone(),
            url: config.url.clone(),
            fingerprint: config.fingerprint.clone(),
            token_file: config.token_file.clone(),
            data_dir: config.data_dir.join("text"),
            protocol: config.text_protocol,
        }
    }

    pub(crate) fn prepare_text(config: &UiConfig, strict_cache: bool) -> Result<crate::text::store::Store, String> {
        let text_config = Self::text_config(config);
        if let Ok(metadata) = std::fs::symlink_metadata(&text_config.data_dir)
            && (!metadata.is_dir() || metadata.file_type().is_symlink())
        {
            return Err("Каталог сообщений недоступен для безопасного чтения".into());
        }
        let store = crate::text::store::Store::open(&text_config.data_dir).map_err(|e| format!("text store: {e}"))?;
        store.validate_endpoint(&config.server_id, &config.fingerprint)?;
        if strict_cache {
            crate::text::validate_directory_readonly(&text_config)?;
        }
        Ok(store)
    }

    fn start_text(
        config: &UiConfig,
        actor: ActorHandle,
        store: crate::text::store::Store,
    ) -> Result<TextStack, String> {
        let text_config = Self::text_config(config);
        let transport = crate::text::transport_ui::spawn_ui(text_config.clone(), actor);
        let (core, commands, command_rx, _events) = crate::text::driver::DriverCore::with_transport(
            text_config,
            store,
            crate::text::driver::DriverHooks::default(),
            transport,
        );
        let (shutdown_tx, shutdown_rx) = oneshot::channel();

        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| format!("text runtime: {e}"))?;
        std::thread::Builder::new()
            .name("text-driver".into())
            .spawn(move || runtime.block_on(crate::text::driver::run(core, command_rx, shutdown_rx)))
            .map_err(|e| format!("text thread: {e}"))?;

        let (sequenced_tx, mut sequenced_rx) = mpsc::channel::<crate::text::driver::SequencedEvent>(64);
        let (events_tx, _) = broadcast::channel(256);
        let pump_facade = crate::text::facade::Facade::new(commands.clone());
        let pump_events = events_tx.clone();
        std::thread::Builder::new()
            .name("text-events".into())
            .spawn(move || {
                let Ok(runtime) = tokio::runtime::Builder::new_current_thread().enable_all().build() else {
                    return;
                };
                runtime.block_on(async move {
                    if pump_facade.snapshot(Some(sequenced_tx)).await.is_err() {
                        return;
                    }
                    while let Some(sequenced) = sequenced_rx.recv().await {
                        let _ = pump_events.send(event_value(sequenced.seq, &sequenced.event));
                    }
                });
            })
            .map_err(|e| format!("text events thread: {e}"))?;
        Ok(TextStack {
            facade: crate::text::facade::Facade::new(commands),
            shutdown: shutdown_tx,
            events: events_tx,
        })
    }

    pub async fn catalog_get(&self) -> Result<CatalogState, UiError> {
        let value = self.rpc("catalog", OP_CATALOG, json!({})).await?;
        let size = serde_json::to_vec(&value)
            .map_err(|e| UiError::new("bad_catalog", e.to_string()))?
            .len();
        if size > CATALOG_MAX_BYTES {
            return Err(UiError::new(
                "catalog_too_large",
                format!("{size} байт больше {CATALOG_MAX_BYTES}"),
            ));
        }
        let revision = super::transport::catalog_revision(&value)
            .ok_or_else(|| UiError::new("bad_catalog", "нет revision"))?
            .to_string();
        let instance_ids = value
            .get("instance_ids")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect();
        let state = CatalogState {
            value,
            revision,
            instance_ids,
        };
        *self.catalog.lock().await = Some(state.clone());
        Ok(state)
    }

    pub fn data_dir(&self) -> &std::path::Path {
        &self.config.data_dir
    }

    pub fn server_id(&self) -> &str {
        &self.config.server_id
    }

    pub fn connection_events(&self) -> broadcast::Receiver<super::transport::ConnectionEvent> {
        self.actor.connection.subscribe()
    }

    pub async fn subscribe_events(&self, topics: &[&str]) -> Result<Value, UiError> {
        self.rpc(
            "events",
            super::transport::RPC_EVENTS_SUBSCRIBE,
            json!({ "topics": topics }),
        )
        .await
    }

    async fn ensure_catalog(&self) -> Result<CatalogState, UiError> {
        if let Some(catalog) = self.catalog.lock().await.clone() {
            return Ok(catalog);
        }
        self.catalog_get().await
    }

    async fn direct_catalog_rpc(
        &self,
        op: &str,
        instance_id: &str,
        extra: serde_json::Map<String, Value>,
        request_id: &str,
    ) -> Result<Value, UiError> {
        for attempt in 0..2 {
            let catalog = if attempt == 0 {
                self.ensure_catalog().await?
            } else {
                self.catalog_get().await?
            };
            let host_epoch = catalog
                .value
                .get("host_epoch")
                .and_then(Value::as_str)
                .ok_or_else(|| UiError::new("bad_catalog", "в каталоге нет host_epoch"))?
                .to_string();
            let mut wire = serde_json::Map::with_capacity(extra.len() + 4);
            wire.insert("request_id".into(), json!(request_id));
            wire.insert("host_epoch".into(), json!(host_epoch));
            wire.insert("catalog_revision".into(), json!(catalog.revision));
            wire.insert("instance_id".into(), json!(instance_id));
            wire.extend(extra.clone());
            let value = self.rpc("tray", op, Value::Object(wire)).await?;
            match unwrap_response(&value) {
                Ok(out) => return Ok(out),
                Err(err)
                    if attempt == 0
                        && matches!(
                            err.code.as_str(),
                            "stale_host_epoch" | "stale_catalog_revision" | "stale_catalog"
                        ) =>
                {
                    continue;
                }
                Err(err) => return Err(err),
            }
        }
        unreachable!()
    }

    pub async fn direct_query(&self, instance_id: &str, query_id: &str, input: Value) -> Result<Value, UiError> {
        let mut extra = serde_json::Map::with_capacity(2);
        extra.insert("query_id".into(), json!(query_id));
        extra.insert("input".into(), input);
        self.direct_catalog_rpc(OP_QUERY, instance_id, extra, &journal::new_request_id())
            .await
    }

    pub async fn direct_command(&self, instance_id: &str, command_id: &str, input: Value) -> Result<Value, UiError> {
        self.direct_command_with_revision(instance_id, command_id, input, "none")
            .await
    }

    pub async fn direct_command_with_revision(
        &self,
        instance_id: &str,
        command_id: &str,
        input: Value,
        expected_resource_revision: &str,
    ) -> Result<Value, UiError> {
        self.direct_command_with_request(
            instance_id,
            command_id,
            input,
            expected_resource_revision,
            &journal::new_request_id(),
        )
        .await
    }

    pub async fn direct_command_with_request(
        &self,
        instance_id: &str,
        command_id: &str,
        input: Value,
        expected_resource_revision: &str,
        request_id: &str,
    ) -> Result<Value, UiError> {
        let mut extra = serde_json::Map::with_capacity(3);
        extra.insert("command_id".into(), json!(command_id));
        extra.insert("expected_resource_revision".into(), json!(expected_resource_revision));
        extra.insert("input".into(), input);
        self.direct_catalog_rpc(OP_COMMAND, instance_id, extra, request_id)
            .await
    }

    pub async fn direct_gitlab_credentials(&self, operation: &str, input: Value) -> Result<Value, UiError> {
        let mut request = super::credentials::Request::parse(operation, input)?;
        let _ = self.ensure_catalog().await?;
        let payload = json!({
            "instance_id": "gitlab",
            "input": std::mem::take(&mut request.input),
        });
        let (result, write_attempted) = self
            .credential_rpc_direct("gitlab", operation, payload, super::credentials::FEATURE, None)
            .await;
        match result {
            Ok(value) => request.receipt(value),
            Err(error) => Err(super::credentials::safe_error(error, write_attempted)),
        }
    }

    pub async fn direct_credential_mutate_v2(
        &self,
        instance_id: &str,
        capability_id: &str,
        max_secret_bytes: usize,
        operation: super::credential_v2::Operation,
        expected_revision: &str,
        secret: Option<String>,
    ) -> Result<Value, UiError> {
        let mut request = super::credential_v2::direct_mutation(
            instance_id,
            capability_id,
            max_secret_bytes,
            operation,
            expected_revision,
            secret,
        )?;
        let catalog = self
            .catalog_get()
            .await
            .map_err(|error| super::credential_v2::safe_error(error, false))?;
        if !catalog.instance_ids.iter().any(|id| id == request.instance_id()) {
            return Err(UiError::new("unsupported", "Подключение недоступно"));
        }
        let feature = request.feature().to_string();
        let input = request.take_wire();
        let (result, attempted) = self
            .credential_rpc_direct(
                "tray",
                super::credential_v2::WIRE_MUTATE,
                input,
                &feature,
                Some(catalog.revision),
            )
            .await;
        result
            .map_err(|error| super::credential_v2::safe_error(error, attempted))
            .and_then(|value| request.receipt(value))
    }

    fn envelope(
        &self,
        ctx: &BridgeCtx,
        catalog: &CatalogState,
        rest: serde_json::Map<String, Value>,
    ) -> Result<Value, UiError> {
        self.envelope_with(ctx, catalog, journal::new_request_id(), rest)
    }

    fn envelope_with(
        &self,
        ctx: &BridgeCtx,
        catalog: &CatalogState,
        request_id: String,
        rest: serde_json::Map<String, Value>,
    ) -> Result<Value, UiError> {
        let instance_id = ctx
            .binding
            .as_ref()
            .map(|b| b.instance_id.as_str())
            .ok_or_else(|| UiError::new("binding_required", "запрос требует backend привязку"))?;
        let host_epoch = catalog
            .value
            .get("host_epoch")
            .and_then(Value::as_str)
            .ok_or_else(|| UiError::new("bad_catalog", "в каталоге нет host_epoch"))?
            .to_string();
        let mut obj = serde_json::Map::new();
        obj.insert("request_id".into(), json!(request_id));
        obj.insert("host_epoch".into(), json!(host_epoch));
        obj.insert("catalog_revision".into(), json!(catalog.revision));
        obj.insert("instance_id".into(), json!(instance_id));
        obj.extend(rest);
        Ok(Value::Object(obj))
    }

    pub async fn query(&self, ctx: &BridgeCtx, query_id: &str, input: Value) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;
        let mut rest = serde_json::Map::new();
        rest.insert("query_id".into(), json!(query_id));
        rest.insert("input".into(), input);
        let wire = self.envelope(ctx, &catalog, rest)?;
        let value = self.rpc(&ctx.owner.group(), OP_QUERY, wire).await?;
        unwrap_response(&value)
    }

    pub async fn command(
        &self,
        ctx: &BridgeCtx,
        command_id: &str,
        input: Value,
        expected_resource_revision: Option<String>,
    ) -> Result<Value, UiError> {
        self.command_with_key(ctx, command_id, input, expected_resource_revision, None)
            .await
    }

    pub async fn command_with_key(
        &self,
        ctx: &BridgeCtx,
        command_id: &str,
        input: Value,
        expected_resource_revision: Option<String>,
        operation_key: Option<String>,
    ) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;

        let expected_resource_revision = expected_resource_revision.ok_or_else(|| {
            UiError::new(
                "revision_required",
                format!("команда {command_id} требует expected_resource_revision"),
            )
        })?;
        let definition_hash = self.definition_hash(&catalog, ctx, command_id)?;
        let owner = ctx.owner.group();
        let (operation_id, request_id, created) = self
            .journal
            .lock()
            .unwrap()
            .begin_keyed_bound(
                journal::BeginIntent {
                    server_id: &self.config.server_id,
                    owner: &owner,
                    command_id,
                    input: input.clone(),
                    expected_resource_revision: Some(expected_resource_revision.clone()),
                    definition_hash,
                    binding: ctx.binding.clone(),
                },
                operation_key,
            )
            .map_err(UiError::message)?;
        if !created {
            return self.command_status_with_recovery(ctx, &operation_id).await;
        }
        let mut rest = serde_json::Map::new();
        rest.insert("command_id".into(), json!(command_id));
        rest.insert("input".into(), input);
        rest.insert("expected_resource_revision".into(), json!(expected_resource_revision));
        let wire = self.envelope_with(ctx, &catalog, request_id, rest)?;
        let result = match self.rpc(&owner, OP_COMMAND, wire).await {
            Ok(value) => match unwrap_response(&value) {
                Ok(receipt) => Ok(receipt),

                Err(e) if proven_rejected(&e.code) => Err(Outcome::Blocked(format!("{}: {}", e.code, e.message))),
                Err(e) => Err(Outcome::Unknown(format!("{}: {}", e.code, e.message))),
            },
            Err(e) => Err(outcome_unknown(e)),
        };
        self.finish(operation_id, result).await
    }

    pub async fn credential_command(&self, ctx: &BridgeCtx, operation: &str, input: Value) -> Result<Value, UiError> {
        let mut request = super::credentials::Request::parse(operation, input)?;
        let catalog = self.current_catalog().await?;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;
        let binding = ctx
            .binding
            .as_ref()
            .ok_or_else(|| UiError::new("binding_required", "Подключение требует привязку к серверу"))?;
        let input = json!({"instance_id": binding.instance_id, "input": std::mem::take(&mut request.input)});
        let (result, write_attempted) = self
            .credential_rpc(ctx, operation, input, super::credentials::FEATURE)
            .await;
        match result {
            Ok(value) => request.receipt(value),
            Err(error) => Err(super::credentials::safe_error(error, write_attempted)),
        }
    }

    pub async fn credential_mutate_v2(&self, ctx: &BridgeCtx, input: Value) -> Result<Value, UiError> {
        let mut request = self.credentials.mutation(ctx, input)?;
        self.check_credential_catalog(ctx, request.instance_id()).await?;
        let feature = request.feature().to_string();
        let input = request.take_wire();
        let (result, attempted) = self
            .credential_rpc(ctx, super::credential_v2::WIRE_MUTATE, input, &feature)
            .await;
        let receipt = result
            .map_err(|error| super::credential_v2::safe_error(error, attempted))
            .and_then(|value| request.receipt(value));
        match receipt {
            Ok(value) => Ok(json!({"status": "confirmed", "receipt": value})),
            Err(error) if error.code == "outcome_unknown" => {
                Ok(json!({"status": "unknown", "request_id": request.request_id()}))
            }
            Err(error) => Err(error),
        }
    }

    pub async fn credential_receipt_v2(&self, ctx: &BridgeCtx, input: Value) -> Result<Value, UiError> {
        let mut request = self.credentials.lookup(ctx, input)?;
        self.check_credential_catalog(ctx, request.instance_id()).await?;
        let feature = request.feature().to_string();
        let input = request.take_wire();
        let (result, attempted) = self
            .credential_rpc(ctx, super::credential_v2::WIRE_RECEIPT, input, &feature)
            .await;
        result
            .map_err(|error| super::credential_v2::safe_error(error, attempted))
            .and_then(|value| request.receipt(value))
    }

    async fn check_credential_catalog(&self, ctx: &BridgeCtx, instance_id: &str) -> Result<(), UiError> {
        let catalog = self
            .catalog_get()
            .await
            .map_err(|error| super::credential_v2::safe_error(error, false))?;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)
            .map_err(|_| UiError::new("stale_catalog", "Обнови каталог подключений"))?;
        if !catalog.instance_ids.iter().any(|id| id == instance_id) {
            return Err(UiError::new("unsupported", "Подключение недоступно"));
        }
        Ok(())
    }

    async fn credential_rpc(
        &self,
        ctx: &BridgeCtx,
        operation: &str,
        input: Value,
        feature: &str,
    ) -> (Result<Value, UiError>, bool) {
        let catalog_rev = if feature == super::credentials::FEATURE {
            None
        } else {
            ctx.catalog_token.clone()
        };
        self.credential_rpc_direct(&ctx.owner.group(), operation, input, feature, catalog_rev)
            .await
    }

    async fn credential_rpc_direct(
        &self,
        group: &str,
        operation: &str,
        input: Value,
        feature: &str,
        required_catalog_revision: Option<String>,
    ) -> (Result<Value, UiError>, bool) {
        let (respond, response) = oneshot::channel();
        let (attempted, mut write_attempted) = oneshot::channel();
        let deadline = tokio::time::Instant::now() + std::time::Duration::from_secs(20);
        let result = tokio::time::timeout_at(deadline, async {
            self.actor
                .commands
                .send(ActorCommand::Rpc {
                    group: group.to_string(),
                    op: operation.to_string(),
                    input,
                    respond,
                    write_signal: Some(WriteSignal::Credential {
                        deadline,
                        attempted,
                        required_feature: feature.to_string(),
                        required_catalog_revision,
                    }),
                })
                .await
                .map_err(|_| UiError::new("actor_down", "transport actor остановлен"))?;
            response
                .await
                .map_err(|_| UiError::new("actor_down", "transport actor снял ответ"))?
        })
        .await
        .unwrap_or_else(|_| Err(UiError::new("outcome_unknown", "Срок ожидания истёк")));
        (
            result,
            super::transport::finish_credential_attempt(&mut write_attempted),
        )
    }

    pub async fn retry_command(&self, ctx: &BridgeCtx, operation_id: &str) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        let record = self.record(operation_id)?;
        let resolved = self.command_context(ctx, &record)?;
        let ctx = &resolved;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;
        if record.status != journal::Status::Unknown {
            return Err(UiError::new(
                "replay_unavailable",
                format!("retry только для unknown, статус {:?}", record.status),
            ));
        }
        let definition_hash = self.definition_hash(&catalog, ctx, &record.command_id)?;
        if definition_hash != record.definition_hash {
            return Err(UiError::new(
                "replay_mismatch",
                "определение команды изменилось после исходной отправки",
            ));
        }
        self.journal
            .lock()
            .unwrap()
            .mark_retry(operation_id)
            .map_err(UiError::message)?;
        let mut rest = serde_json::Map::new();
        rest.insert("command_id".into(), json!(record.command_id));
        rest.insert("input".into(), record.input.clone());
        rest.insert(
            "expected_resource_revision".into(),
            json!(record.expected_resource_revision.clone().unwrap_or_default()),
        );
        let wire = self.envelope_with(ctx, &catalog, record.request_id.clone(), rest)?;
        let result = match self.rpc(&ctx.owner.group(), OP_COMMAND, wire).await {
            Ok(value) => match unwrap_response(&value) {
                Ok(receipt) => Ok(receipt),

                Err(e) if proven_rejected(&e.code) => Err(Outcome::Blocked(format!("{}: {}", e.code, e.message))),
                Err(e) => Err(Outcome::Unknown(format!("{}: {}", e.code, e.message))),
            },
            Err(e) => Err(outcome_unknown(e)),
        };
        self.finish(operation_id.to_string(), result).await
    }

    pub async fn recover_command(&self, ctx: &BridgeCtx, operation_id: &str) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        let record = self.record(operation_id)?;
        let resolved = self.command_context(ctx, &record)?;
        let ctx = &resolved;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;
        if record.status != journal::Status::Unknown {
            return Err(UiError::new(
                "recovery_unavailable",
                format!("recovery только для unknown, статус {:?}", record.status),
            ));
        }
        let request_query = self.request_query(&catalog, ctx, &record.command_id)?;
        let mut rest = serde_json::Map::new();
        rest.insert("query_id".into(), json!(request_query));
        rest.insert("input".into(), json!({"request_id": record.request_id}));
        let wire = self.envelope(ctx, &catalog, rest)?;
        let answer = self.rpc(&ctx.owner.group(), OP_QUERY, wire).await;
        let result = match answer {
            Ok(value) => match unwrap_response(&value) {
                Ok(answer) => match journal::parse_recovery(&answer) {
                    RecoveryOutcome::Done(receipt) => {
                        let intent = self.record(operation_id)?;
                        if receipt.matches(&intent) {
                            Ok(answer.get("receipt").cloned().unwrap_or(Value::Null))
                        } else {
                            Err(Outcome::Blocked(
                                "receipt recovery не совпал с намерением команды".to_string(),
                            ))
                        }
                    }
                    RecoveryOutcome::NotRecorded => Err(Outcome::Unknown("сервер не зафиксировал команду".to_string())),
                    RecoveryOutcome::Bad(reason) => Err(Outcome::Blocked(reason)),
                },
                Err(e) => Err(Outcome::Blocked(format!("{}: {}", e.code, e.message))),
            },
            Err(e) => Err(Outcome::Unknown(format!("{}: {}", e.code, e.message))),
        };
        self.finish(operation_id.to_string(), result).await
    }

    pub async fn command_status(&self, ctx: &BridgeCtx, operation_id: &str) -> Result<Value, UiError> {
        let record = self.record(operation_id)?;
        self.command_context(ctx, &record)?;
        Ok(status_value(&record))
    }

    pub async fn command_status_with_recovery(&self, ctx: &BridgeCtx, operation_id: &str) -> Result<Value, UiError> {
        let current = self.command_status(ctx, operation_id).await?;
        if current.get("status").and_then(Value::as_str) != Some("unknown") {
            return Ok(current);
        }
        match self.recover_command(ctx, operation_id).await {
            Ok(status) => Ok(status),
            Err(_) => Ok(current),
        }
    }

    pub async fn docs_read(&self, ctx: &BridgeCtx, doc_id: &str, section_id: &str) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        super::bindings::validate(ctx, &self.config, &catalog, &self.profile)?;
        let host_epoch = catalog
            .value
            .get("host_epoch")
            .and_then(Value::as_str)
            .ok_or_else(|| UiError::new("bad_catalog", "в каталоге нет host_epoch"))?
            .to_string();
        self.rpc(
            "catalog",
            OP_DOCS,
            json!({
                "doc_id": doc_id,
                "section_id": section_id,
                "host_epoch": host_epoch,
                "catalog_revision": catalog.revision,
            }),
        )
        .await
    }

    fn check_owner(&self, ctx: &BridgeCtx) -> Result<(), UiError> {
        match &ctx.owner {
            OwnerRef::Client { instance_id } => {
                if self.profile.instance(instance_id).is_some() {
                    Ok(())
                } else {
                    Err(UiError::new(
                        "unknown_instance",
                        format!("'{instance_id}' нет в профиле"),
                    ))
                }
            }
            OwnerRef::Backend { server_id, .. } => {
                if server_id == &self.config.server_id {
                    Ok(())
                } else {
                    Err(UiError::new(
                        "wrong_server",
                        format!("owner server_id '{server_id}' вместо '{}'", self.config.server_id),
                    ))
                }
            }
        }
    }

    fn draft_key(&self, ctx: &BridgeCtx, wire: &DraftKeyWire) -> Result<DraftKey, UiError> {
        self.check_owner(ctx)?;
        Ok(DraftKey {
            owner: ctx.owner.group(),
            surface: format!("{}:{}", wire.surface.kind, wire.surface.local_id),
            context_contract: wire.context_contract.clone(),
            scope_key: wire.scope_key.clone(),
        })
    }

    pub fn draft_read(&self, ctx: &BridgeCtx, wire: &DraftKeyWire) -> Result<Option<Value>, UiError> {
        let key = self.draft_key(ctx, wire)?;
        let entry = self
            .drafts
            .lock()
            .unwrap()
            .read_checked(&key)
            .map_err(draft_error)?
            .cloned();
        Ok(entry.map(|entry| {
            json!({
                "value": entry.value,
                "draft_schema_version": entry.draft_schema_version,
            })
        }))
    }

    fn preference_key(&self, ctx: &BridgeCtx, wire: &PreferenceKeyWire) -> Result<PreferenceKey, UiError> {
        self.check_owner(ctx)?;
        if wire.surface.kind != "surface"
            || wire.surface.local_id.is_empty()
            || wire.surface.local_id.chars().any(char::is_control)
        {
            return Err(UiError::new("bad_preference_scope", "Настройке нужна область экрана"));
        }
        Ok(PreferenceKey {
            owner: ctx.owner.group(),
            surface: format!("surface:{}", wire.surface.local_id),
            namespace: wire.namespace.clone(),
        })
    }

    pub fn preference_read(&self, ctx: &BridgeCtx, wire: &PreferenceKeyWire) -> Result<Option<Value>, UiError> {
        let key = self.preference_key(ctx, wire)?;
        self.preferences.lock().unwrap().read(&key).map_err(UiError::message)
    }

    pub fn preference_save(&self, ctx: &BridgeCtx, wire: &PreferenceKeyWire, value: Value) -> Result<(), UiError> {
        let key = self.preference_key(ctx, wire)?;
        self.preferences
            .lock()
            .unwrap()
            .save(key, value)
            .map_err(UiError::message)
    }

    pub fn draft_save(
        &self,
        ctx: &BridgeCtx,
        wire: &DraftKeyWire,
        value: Value,
        draft_schema_version: String,
    ) -> Result<(), UiError> {
        let key = self.draft_key(ctx, wire)?;
        self.drafts
            .lock()
            .unwrap()
            .save(key, value, draft_schema_version)
            .map_err(draft_error)
    }

    pub fn draft_delete(&self, ctx: &BridgeCtx, wire: &DraftKeyWire) -> Result<bool, UiError> {
        let key = self.draft_key(ctx, wire)?;
        self.drafts.lock().unwrap().delete(&key).map_err(draft_error)
    }

    async fn current_catalog(&self) -> Result<CatalogState, UiError> {
        self.catalog
            .lock()
            .await
            .clone()
            .ok_or_else(|| UiError::new("catalog_required", "catalog.get ещё не выполнен"))
    }

    fn command_context(&self, ctx: &BridgeCtx, record: &Record) -> Result<BridgeCtx, UiError> {
        self.check_owner(ctx)?;
        if record.owner != ctx.owner.group() || record.server_id != self.config.server_id {
            return Err(UiError::new("forbidden", "чужая запись журнала"));
        }
        let binding = record
            .binding
            .clone()
            .unwrap_or_else(|| super::bindings::BackendBinding {
                endpoint: "primary".to_string(),
                instance_id: ctx.owner.instance_id().to_string(),
            });
        if ctx.binding.as_ref().is_some_and(|selected| selected != &binding) {
            return Err(UiError::new("forbidden", "команда принадлежит другой привязке"));
        }
        let mut resolved = ctx.clone();
        resolved.binding = Some(binding);
        Ok(resolved)
    }

    fn definition_hash(&self, catalog: &CatalogState, ctx: &BridgeCtx, command_id: &str) -> Result<String, UiError> {
        let instance_id = ctx
            .binding
            .as_ref()
            .map(|binding| binding.instance_id.as_str())
            .ok_or_else(|| UiError::new("binding_required", "Команда требует привязку к серверу"))?;
        let rows = catalog.value.get("command_definitions").and_then(Value::as_array);
        rows.and_then(|rows| {
            rows.iter().find(|row| {
                row.get("instance_id").and_then(Value::as_str) == Some(instance_id)
                    && row.get("command_id").and_then(Value::as_str) == Some(command_id)
            })
        })
        .and_then(|row| row.get("definition_sha256"))
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| {
            UiError::new(
                "unknown_command",
                format!("в каталоге нет определения {command_id} для {instance_id}"),
            )
        })
    }

    fn request_query(&self, catalog: &CatalogState, ctx: &BridgeCtx, command_id: &str) -> Result<String, UiError> {
        let instance_id = ctx
            .binding
            .as_ref()
            .map(|binding| binding.instance_id.as_str())
            .ok_or_else(|| UiError::new("binding_required", "Команда требует привязку к серверу"))?;
        catalog
            .value
            .get("k_catalog")
            .and_then(|k| k.get("commands"))
            .and_then(Value::as_array)
            .and_then(|rows| {
                rows.iter()
                    .find(|row| {
                        row.get("instance_id").and_then(Value::as_str) == Some(instance_id)
                            && row.get("local_id").and_then(Value::as_str) == Some(command_id)
                    })
                    .and_then(|row| {
                        row.get("payload")
                            .and_then(|p| p.get("request_query"))
                            .and_then(|q| q.get("id"))
                            .and_then(Value::as_str)
                            .map(str::to_string)
                    })
            })
            .ok_or_else(|| {
                UiError::new(
                    "recovery_unavailable",
                    format!("в payload команды {command_id} нет request_query"),
                )
            })
    }

    fn record(&self, operation_id: &str) -> Result<Record, UiError> {
        self.journal
            .lock()
            .unwrap()
            .record(operation_id)
            .cloned()
            .ok_or_else(|| UiError::new("unknown_operation", format!("{operation_id}: нет записи")))
    }

    async fn finish(&self, operation_id: String, outcome: Result<Value, journal::Outcome>) -> Result<Value, UiError> {
        let settled = match outcome {
            Ok(value) => Outcome::Response(value),
            Err(outcome) => outcome,
        };
        self.journal
            .lock()
            .unwrap()
            .settle(&operation_id, settled)
            .map_err(UiError::message)?;
        let record = self.record(&operation_id)?;
        Ok(status_value(&record))
    }

    async fn rpc(&self, group: &str, op: &str, input: Value) -> Result<Value, UiError> {
        let (tx, rx) = oneshot::channel();
        self.actor
            .commands
            .send(ActorCommand::Rpc {
                group: group.to_string(),
                op: op.to_string(),
                input,
                respond: tx,
                write_signal: None,
            })
            .await
            .map_err(|_| UiError::new("actor_down", "transport actor остановлен"))?;
        rx.await
            .map_err(|_| UiError::new("actor_down", "transport actor снял ответ"))?
    }

    pub async fn text_snapshot(&self) -> Result<Value, UiError> {
        let snapshot = self.text.peek().await.map_err(UiError::message)?;
        Ok(json!({
            "cursor": snapshot.cursor,
            "connected": snapshot.connected,
            "hello": snapshot.hello.map(Self::hello_value),
            "remembered_directory": snapshot.remembered_directory.map(Self::hello_value),
            "directory_refresh_supported": snapshot.directory_refresh_supported,
            "conversation_provider_instance_id": snapshot.conversation_provider_instance_id,
            "commands": snapshot.commands,
        }))
    }

    pub async fn text_directory_refresh(&self) -> Result<Value, UiError> {
        self.text.refresh_directory().await.map_err(Self::text_error)?;
        self.text_snapshot().await
    }

    pub async fn text_submit(
        &self,
        conversation_id: String,
        text: String,
        mode: Option<String>,
        target_turn_id: Option<String>,
    ) -> Result<Value, UiError> {
        let mode = Self::text_mode(mode.as_deref())?;
        let local_id = self
            .text
            .submit(conversation_id, text, mode, target_turn_id)
            .await
            .map_err(Self::text_error)?;
        Ok(json!({ "local_id": local_id }))
    }

    pub async fn text_cancel(&self, conversation_id: String, turn_id: String) -> Result<Value, UiError> {
        let local_id = self
            .text
            .cancel(conversation_id, turn_id)
            .await
            .map_err(Self::text_error)?;
        Ok(json!({ "local_id": local_id }))
    }

    pub async fn text_submit_bound(
        &self,
        conversation_id: String,
        text: String,
        mode: Option<String>,
        target_turn_id: Option<String>,
        model_ref: Option<crate::text::wire::ModelRef>,
        operation_key: Option<String>,
    ) -> Result<Value, UiError> {
        if model_ref.is_none() && operation_key.is_none() {
            return self.text_submit(conversation_id, text, mode, target_turn_id).await;
        }
        let mode = Self::text_mode(mode.as_deref())?;
        let local_id = self
            .text
            .submit_bound(conversation_id, text, mode, target_turn_id, model_ref, operation_key)
            .await
            .map_err(Self::text_error)?;
        Ok(json!({"local_id":local_id}))
    }

    pub async fn text_read(
        &self,
        kind: String,
        conversation_id: String,
        turn_id: Option<String>,
        before_seq: Option<u64>,
        limit: Option<u8>,
    ) -> Result<Value, UiError> {
        let read = match (kind.as_str(), turn_id) {
            ("get", Some(turn_id)) => crate::text::driver::Read::Get {
                conversation_id,
                turn_id,
            },
            ("get", None) => return Err(UiError::new("bad_read", "get требует turn_id")),
            ("history", _) => crate::text::driver::Read::History {
                conversation_id,
                before_seq,

                limit: limit.unwrap_or(10).clamp(1, 10),
            },
            _ => return Err(UiError::new("bad_read", format!("kind {kind}"))),
        };
        let result = self.text.read(read).await.map_err(Self::text_error)?;
        let entries: Vec<Value> = result.entries.iter().map(|entry| entry.raw.clone()).collect();
        Ok(json!({ "entries": entries, "next_before_seq": result.next_before_seq }))
    }

    pub fn text_events(&self) -> broadcast::Receiver<Value> {
        self.text_events.subscribe()
    }

    pub async fn text_retry(&self, local_id: String) -> Result<Value, UiError> {
        self.text.retry(local_id).await.map_err(Self::text_error)?;
        Ok(json!({}))
    }

    pub async fn text_discard(&self, local_id: String) -> Result<Value, UiError> {
        self.text.discard(local_id).await.map_err(UiError::message)?;
        Ok(json!({}))
    }

    fn hello_value(hello: crate::text::wire::Hello) -> Value {
        json!({
            "server_id": hello.server_id,
            "conversations": hello
                .conversations
                .iter()
                .map(|c| json!({ "conversation_id": c.conversation_id, "title": c.title }))
                .collect::<Vec<_>>(),
            "default_conversation_id": hello.default_conversation_id,
        })
    }

    fn text_error(error: String) -> UiError {
        if error == "input_discarded" {
            UiError::new(
                "input_discarded",
                "Эта отправка отменена. Текст сохранён для нового действия",
            )
        } else if error == "input_id_conflict" {
            UiError::new("input_id_conflict", "Ключ отправки уже использован с другим сообщением")
        } else if error == "bad_operation_key" {
            UiError::new(
                "bad_operation_key",
                "Отправке с выбором модели нужен устойчивый ключ действия",
            )
        } else if error == crate::text::driver::TEXT_UNSUPPORTED_ERROR {
            UiError::new(
                "unsupported",
                "Сервер не поддерживает текстовый протокол в этом подключении",
            )
        } else {
            UiError::message(error)
        }
    }

    fn text_mode(mode: Option<&str>) -> Result<crate::text::wire::Mode, UiError> {
        match mode.unwrap_or("queued") {
            "queued" => Ok(crate::text::wire::Mode::Queued),
            "interrupt" => Ok(crate::text::wire::Mode::Interrupt),
            other => Err(UiError::new("bad_mode", format!("mode {other}"))),
        }
    }
}

struct TextStack {
    facade: crate::text::facade::Facade,
    shutdown: oneshot::Sender<()>,
    events: broadcast::Sender<Value>,
}

fn event_value(seq: u64, event: &crate::text::driver::Event) -> Value {
    use crate::text::driver::Event;
    match event {
        Event::Connected => json!({ "seq": seq, "kind": "connected" }),
        Event::HelloRejected { reason } => json!({ "seq": seq, "kind": "hello_rejected", "reason": reason }),
        Event::Disconnected { reason } => json!({ "seq": seq, "kind": "disconnected", "reason": reason }),
        Event::Sent {
            local_id,
            request_id,
            op,
        } => {
            json!({ "seq": seq, "kind": "sent", "local_id": local_id, "request_id": request_id, "op": op })
        }
        Event::Confirmed { local_id, receipt } => {
            json!({ "seq": seq, "kind": "confirmed", "local_id": local_id, "receipt": receipt })
        }
        Event::Blocked { local_id, error } => {
            json!({ "seq": seq, "kind": "blocked", "local_id": local_id, "error": error })
        }
        Event::TransientError {
            local_id,
            code,
            message,
        } => {
            json!({ "seq": seq, "kind": "transient_error", "local_id": local_id, "code": code, "message": message })
        }
        Event::TerminalRead { local_id, state } => {
            json!({ "seq": seq, "kind": "terminal_read", "local_id": local_id, "state": format!("{state:?}") })
        }
        Event::TerminalRemoveFailed { turn_id, reason } => {
            json!({ "seq": seq, "kind": "terminal_remove_failed", "turn_id": turn_id, "reason": reason })
        }
        Event::Deleted { local_id } => json!({ "seq": seq, "kind": "deleted", "local_id": local_id }),
        Event::Stopped => json!({ "seq": seq, "kind": "stopped" }),
    }
}

fn status_value(record: &Record) -> Value {
    json!({
        "operation_id": record.operation_id,
        "status": record.status,
        "receipt": record.result,
        "error": record.error,
    })
}

fn outcome_unknown(error: UiError) -> journal::Outcome {
    journal::Outcome::Unknown(format!("{}: {}", error.code, error.message))
}

fn proven_rejected(code: &str) -> bool {
    matches!(code, "stale_revision")
}

#[cfg(test)]
mod startup_tests {
    use super::*;

    #[test]
    fn controller_starts_without_an_ambient_tokio_runtime() {
        let dir = std::env::temp_dir().join(format!(
            "controller-sync-start-{}-{}",
            std::process::id(),
            journal::new_request_id()
        ));
        let config = UiConfig {
            text_protocol: crate::text::wire::TextProtocol::V1,
            server_id: "sync-start".into(),
            url: "wss://unused.invalid/ws".into(),
            fingerprint: "AA".repeat(32),
            token_file: dir.join("missing-token"),
            data_dir: dir.clone(),
            product_profile_id: "sync-start".into(),
        };
        let controller = Controller::start_with_profile(config, "{}").expect("controller starts");
        let snapshot = tauri::async_runtime::block_on(controller.text_snapshot()).expect("text driver responds");
        assert_eq!(snapshot["connected"], false);
        drop(controller);
        let root_lease = DirLock::acquire(&dir).expect("controller released root state");
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(2);
        let text_lease = loop {
            match DirLock::acquire(&dir.join("text")) {
                Ok(lease) => break lease,
                Err(error) => {
                    assert!(std::time::Instant::now() < deadline, "text state still owned: {error}");
                    std::thread::yield_now();
                }
            }
        };
        drop(text_lease);
        drop(root_lease);
        std::fs::remove_dir_all(&dir).expect("remove released test state");
        assert!(!dir.exists());
    }
}

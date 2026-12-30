//! Queries and journaled commands against a specific UI catalog snapshot.

use serde_json::{Value, json};

use super::{Controller, outcome_unknown, proven_rejected};
use crate::ui::UiError;
use crate::ui::bindings::{self, BridgeCtx, CatalogState};
use crate::ui::journal::{self, Outcome};
use crate::ui::transport::{OP_COMMAND, OP_QUERY, unwrap_response};

impl Controller {
    pub async fn query(&self, ctx: &BridgeCtx, query_id: &str, input: Value) -> Result<Value, UiError> {
        let catalog = self.current_catalog().await?;
        self.query_in_catalog(&catalog, ctx, query_id, input).await
    }

    pub(in crate::ui) async fn query_in_catalog(
        &self,
        catalog: &CatalogState,
        ctx: &BridgeCtx,
        query_id: &str,
        input: Value,
    ) -> Result<Value, UiError> {
        bindings::validate(ctx, &self.config, catalog, &self.profile)?;
        let mut rest = serde_json::Map::new();
        rest.insert("query_id".into(), json!(query_id));
        rest.insert("input".into(), input);
        let wire = self.envelope(ctx, catalog, rest)?;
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
        self.command_in_catalog(
            &catalog,
            ctx,
            command_id,
            input,
            expected_resource_revision,
            operation_key,
        )
        .await
    }

    pub(in crate::ui) async fn command_in_catalog(
        &self,
        catalog: &CatalogState,
        ctx: &BridgeCtx,
        command_id: &str,
        input: Value,
        expected_resource_revision: Option<String>,
        operation_key: Option<String>,
    ) -> Result<Value, UiError> {
        bindings::validate(ctx, &self.config, catalog, &self.profile)?;

        let expected_resource_revision = expected_resource_revision.ok_or_else(|| {
            UiError::new(
                "revision_required",
                format!("команда {command_id} требует expected_resource_revision"),
            )
        })?;
        let definition_hash = self.definition_hash(catalog, ctx, command_id)?;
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
        let wire = self.envelope_with(ctx, catalog, request_id, rest)?;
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
}

//! Plugin-owned connection forms in the published UI catalog.

use std::collections::HashSet;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use tauri::State;

use crate::ui::UiError;
use crate::ui::bindings::{BackendBinding, BridgeCtx, CatalogState, OwnerRef};
use crate::ui::controller::Controller;

const CONNECTION_GROUP: &str = "connections";
const FORM_RENDERER: &str = "form.v0";

#[derive(Serialize)]
pub struct ConnectionsCatalog {
    host_epoch: String,
    catalog_revision: String,
    views: Vec<ConnectionView>,
}

#[derive(Deserialize)]
pub struct ConnectionRef {
    instance_id: String,
    local_id: String,
    host_epoch: String,
    catalog_revision: String,
}

#[derive(Deserialize, Serialize)]
struct ConnectionView {
    instance_id: String,
    local_id: String,
    payload: Form,
}

#[derive(Deserialize, Serialize)]
struct Form {
    title: String,
    group: String,
    order: i64,
    renderer: String,
    query: Query,
    fields: Vec<Field>,
    actions: Vec<Action>,
    revision_field: String,
}

#[derive(Deserialize, Serialize)]
struct Query {
    id: String,
}

#[derive(Deserialize, Serialize)]
struct Field {
    id: String,
    label: String,
    #[serde(rename = "type")]
    kind: FieldKind,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    options: Vec<FieldOption>,
}

#[derive(Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
enum FieldKind {
    Text,
    Select,
}

#[derive(Deserialize, Serialize)]
struct FieldOption {
    value: String,
    label: String,
}

#[derive(Deserialize, Serialize)]
struct Action {
    id: String,
    title: String,
    input_fields: Vec<String>,
    command_ref: CommandRef,
}

#[derive(Deserialize, Serialize)]
struct CommandRef {
    local_id: String,
}

fn connection_rows(catalog: &CatalogState) -> impl Iterator<Item = &Value> {
    catalog.value["k_catalog"]["views"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|row| row["payload"]["group"] == CONNECTION_GROUP && row["payload"]["renderer"] == FORM_RENDERER)
}

impl ConnectionView {
    fn parse(row: &Value) -> Option<Self> {
        let view = Self::deserialize(row).ok()?;
        view.payload.supported().then_some(view)
    }
}

impl ConnectionsCatalog {
    fn from_snapshot(catalog: &CatalogState) -> Result<Self, UiError> {
        let instances: HashSet<_> = catalog.instance_ids.iter().map(String::as_str).collect();
        let mut views: Vec<_> = connection_rows(catalog)
            .filter(|row| row["instance_id"].as_str().is_some_and(|id| instances.contains(id)))
            .filter_map(ConnectionView::parse)
            .collect();
        views.sort_by(|a, b| {
            (a.payload.order, &a.instance_id, &a.local_id).cmp(&(b.payload.order, &b.instance_id, &b.local_id))
        });
        Ok(Self {
            host_epoch: catalog.host_epoch()?.to_owned(),
            catalog_revision: catalog.revision.clone(),
            views,
        })
    }
}

impl Form {
    fn supported(&self) -> bool {
        let fields: HashSet<_> = self.fields.iter().map(|field| &field.id).collect();
        let actions: HashSet<_> = self.actions.iter().map(|action| &action.id).collect();
        fields.len() == self.fields.len()
            && !fields.contains(&self.revision_field)
            && actions.len() == self.actions.len()
            && self.fields.iter().all(|field| match field.kind {
                FieldKind::Text => true,
                FieldKind::Select => {
                    !field.options.is_empty()
                        && field
                            .options
                            .iter()
                            .map(|option| &option.value)
                            .collect::<HashSet<_>>()
                            .len()
                            == field.options.len()
                }
            })
            && self.actions.iter().all(|action| {
                let inputs: HashSet<_> = action.input_fields.iter().collect();
                inputs.len() == action.input_fields.len() && inputs.is_subset(&fields)
            })
    }

    fn values(&self, result: &Value) -> Result<Value, UiError> {
        let mut values = Map::new();
        for key in self
            .fields
            .iter()
            .map(|field| &field.id)
            .chain(std::iter::once(&self.revision_field))
        {
            let value = result[key]
                .as_str()
                .filter(|value| key != &self.revision_field || !value.is_empty())
                .ok_or_else(|| UiError::new("bad_response", "Сервер вернул неполные настройки подключения."))?;
            values.insert(key.clone(), Value::String(value.to_owned()));
        }
        Ok(Value::Object(values))
    }

    fn command(&self, action_id: &str, input: &Map<String, Value>) -> Result<&str, UiError> {
        let action = self
            .actions
            .iter()
            .find(|action| action.id == action_id)
            .ok_or_else(|| UiError::new("unavailable", "Действие отсутствует в форме подключения."))?;
        let valid = input.len() == action.input_fields.len()
            && action.input_fields.iter().all(|key| {
                let Some(value) = input.get(key).and_then(Value::as_str) else {
                    return false;
                };
                self.fields
                    .iter()
                    .find(|field| &field.id == key)
                    .is_some_and(|field| match field.kind {
                        FieldKind::Text => true,
                        FieldKind::Select => field.options.iter().any(|option| option.value == value),
                    })
            });
        if !valid {
            return Err(UiError::new("invalid_input", "Проверьте поля формы подключения."));
        }
        Ok(&action.command_ref.local_id)
    }
}

impl ConnectionRef {
    fn resolve(&self, catalog: &CatalogState) -> Result<Form, UiError> {
        if self.host_epoch != catalog.host_epoch()? || self.catalog_revision != catalog.revision {
            return Err(UiError::new(
                "stale_catalog",
                "Список подключений изменился. Обновите его.",
            ));
        }
        if catalog.instance_ids.contains(&self.instance_id)
            && let Some(view) = connection_rows(catalog)
                .find(|row| row["instance_id"] == self.instance_id && row["local_id"] == self.local_id)
                .and_then(ConnectionView::parse)
        {
            return Ok(view.payload);
        }
        Err(UiError::new("unavailable", "Форма подключения больше недоступна."))
    }

    fn context(&self, server_id: &str) -> BridgeCtx {
        BridgeCtx {
            owner: OwnerRef::Backend {
                server_id: server_id.to_owned(),
                instance_id: self.instance_id.clone(),
            },
            binding: Some(BackendBinding {
                endpoint: "primary".to_owned(),
                instance_id: self.instance_id.clone(),
            }),
            catalog_token: Some(self.catalog_revision.clone()),
        }
    }
}

#[tauri::command]
pub async fn ui_tray_connections_list(controller: State<'_, Controller>) -> Result<ConnectionsCatalog, UiError> {
    ConnectionsCatalog::from_snapshot(&controller.catalog_get().await?)
}

#[tauri::command]
pub async fn ui_tray_connection_read(controller: State<'_, Controller>, view: ConnectionRef) -> Result<Value, UiError> {
    let snapshot = controller.current_catalog().await?;
    let form = view.resolve(&snapshot)?;
    let result = controller
        .query_in_catalog(
            &snapshot,
            &view.context(controller.server_id()),
            &form.query.id,
            json!({}),
        )
        .await?;
    form.values(&result)
}

#[tauri::command]
pub async fn ui_tray_connection_apply(
    controller: State<'_, Controller>,
    view: ConnectionRef,
    action_id: String,
    input: Map<String, Value>,
    expected_revision: String,
) -> Result<Value, UiError> {
    if expected_revision.is_empty() {
        return Err(UiError::new(
            "revision_required",
            "Откройте настройки подключения заново.",
        ));
    }
    let snapshot = controller.current_catalog().await?;
    let form = view.resolve(&snapshot)?;
    let command = form.command(&action_id, &input)?;
    controller
        .command_in_catalog(
            &snapshot,
            &view.context(controller.server_id()),
            command,
            Value::Object(input),
            Some(expected_revision),
            None,
        )
        .await
}

#[cfg(test)]
mod tests;

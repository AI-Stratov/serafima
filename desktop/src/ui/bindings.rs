use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use super::UiError;
use super::config::UiConfig;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "source", rename_all = "snake_case")]
pub enum OwnerRef {
    Client { instance_id: String },
    Backend { server_id: String, instance_id: String },
}

impl OwnerRef {
    pub fn group(&self) -> String {
        match self {
            OwnerRef::Client { instance_id } => format!("client:{instance_id}"),
            OwnerRef::Backend { server_id, instance_id } => format!("backend:{server_id}:{instance_id}"),
        }
    }

    pub fn instance_id(&self) -> &str {
        match self {
            OwnerRef::Client { instance_id } | OwnerRef::Backend { instance_id, .. } => instance_id,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BackendBinding {
    pub endpoint: String,
    pub instance_id: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "snake_case")]
pub struct BridgeCtx {
    pub owner: OwnerRef,
    pub binding: Option<BackendBinding>,
    pub catalog_token: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "snake_case")]
pub struct ClientProfile {
    #[serde(default)]
    pub client_instances: Vec<ClientProfileInstance>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "snake_case")]
pub struct ClientProfileInstance {
    pub instance_id: String,
    #[serde(default)]
    pub bindings: HashMap<String, BackendBinding>,
}

impl ClientProfile {
    pub fn parse(raw: &str) -> Result<ClientProfile, String> {
        serde_json::from_str(raw).map_err(|e| format!("product profile: {e}"))
    }

    pub(crate) fn instance(&self, instance_id: &str) -> Option<&ClientProfileInstance> {
        self.client_instances.iter().find(|i| i.instance_id == instance_id)
    }
}

#[derive(Debug, Clone)]
pub struct CatalogState {
    pub value: serde_json::Value,
    pub revision: String,
    pub instance_ids: Vec<String>,
}

impl CatalogState {
    pub fn host_epoch(&self) -> Result<&str, UiError> {
        self.value["host_epoch"]
            .as_str()
            .filter(|epoch| !epoch.is_empty())
            .ok_or_else(|| UiError::new("bad_catalog", "В каталоге нет идентификатора запущенного сервера."))
    }
}

pub fn validate(
    ctx: &BridgeCtx,
    config: &UiConfig,
    catalog: &CatalogState,
    profile: &ClientProfile,
) -> Result<(), UiError> {
    if ctx.catalog_token.as_deref() != Some(catalog.revision.as_str()) {
        return Err(UiError::new(
            "stale_catalog",
            format!(
                "catalog_token {:?} устарел, текущая ревизия '{}'",
                ctx.catalog_token, catalog.revision
            ),
        ));
    }
    match &ctx.owner {
        OwnerRef::Backend { server_id, instance_id } => {
            if server_id != &config.server_id {
                return Err(UiError::new(
                    "wrong_server",
                    format!("owner server_id '{server_id}' вместо '{}'", config.server_id),
                ));
            }
            if !catalog.instance_ids.iter().any(|id| id == instance_id) {
                return Err(UiError::new(
                    "unknown_instance",
                    format!("'{instance_id}' нет в каталоге"),
                ));
            }
            let Some(binding) = &ctx.binding else {
                return Err(UiError::new("binding_required", "backend owner требует binding"));
            };
            check_binding(binding, instance_id)?;
            Ok(())
        }
        OwnerRef::Client { instance_id } => {
            if ctx.binding.is_none() {
                return match profile.instance(instance_id) {
                    Some(_) => Ok(()),
                    None => Err(UiError::new(
                        "unknown_instance",
                        format!("'{instance_id}' нет в профиле"),
                    )),
                };
            }

            let Some(instance) = profile.instance(instance_id) else {
                return Err(UiError::new(
                    "unknown_instance",
                    format!("'{instance_id}' нет в профиле"),
                ));
            };
            let binding = ctx.binding.as_ref().expect("binding проверен выше");
            if !instance
                .bindings
                .values()
                .any(|allowed| allowed.instance_id == binding.instance_id && allowed.endpoint == binding.endpoint)
            {
                return Err(UiError::new(
                    "binding_not_allowed",
                    format!("привязка '{}' не объявлена за '{instance_id}'", binding.instance_id),
                ));
            }
            check_binding(binding, &binding.instance_id)?;
            if !catalog.instance_ids.iter().any(|id| id == &binding.instance_id) {
                return Err(UiError::new(
                    "unknown_instance",
                    format!("'{}' нет в каталоге", binding.instance_id),
                ));
            }
            Ok(())
        }
    }
}

fn check_binding(binding: &BackendBinding, instance_id: &str) -> Result<(), UiError> {
    if binding.endpoint != "primary" {
        return Err(UiError::new(
            "wrong_endpoint",
            format!("endpoint '{}' вместо 'primary'", binding.endpoint),
        ));
    }
    if binding.instance_id != instance_id {
        return Err(UiError::new(
            "wrong_binding",
            format!(
                "binding '{}' не соответствует owner '{instance_id}'",
                binding.instance_id
            ),
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn config() -> UiConfig {
        UiConfig {
            text_protocol: crate::text::wire::TextProtocol::V1,
            server_id: "srv".into(),
            url: "wss://h".into(),
            fingerprint: "f".into(),
            token_file: "t".into(),
            data_dir: "d".into(),
            product_profile_id: "product-profile".into(),
        }
    }

    fn catalog() -> CatalogState {
        CatalogState {
            value: json!({}),
            revision: "rev-1".into(),
            instance_ids: vec!["backend-1".into()],
        }
    }

    fn profile() -> ClientProfile {
        ClientProfile::parse(
            r#"{"client_instances":[{"instance_id":"client-1","bindings":{"producer":{"endpoint":"primary","instance_id":"backend-1"}}}]}"#,
        )
        .unwrap()
    }

    fn ctx(owner: OwnerRef, binding: Option<BackendBinding>) -> BridgeCtx {
        BridgeCtx {
            owner,
            binding,
            catalog_token: Some("rev-1".into()),
        }
    }

    #[test]
    fn backend_owner_passes_all_checks() {
        let owner = OwnerRef::Backend {
            server_id: "srv".into(),
            instance_id: "backend-1".into(),
        };
        let binding = BackendBinding {
            endpoint: "primary".into(),
            instance_id: "backend-1".into(),
        };
        assert!(validate(&ctx(owner.clone(), Some(binding)), &config(), &catalog(), &profile()).is_ok());
        assert!(
            validate(&ctx(owner, None), &config(), &catalog(), &profile())
                .unwrap_err()
                .code
                .eq("binding_required")
        );
    }

    #[test]
    fn backend_owner_rejections() {
        let binding = |i: &str| BackendBinding {
            endpoint: "primary".into(),
            instance_id: i.into(),
        };
        let wrong_server = ctx(
            OwnerRef::Backend {
                server_id: "other".into(),
                instance_id: "backend-1".into(),
            },
            Some(binding("backend-1")),
        );
        assert_eq!(
            validate(&wrong_server, &config(), &catalog(), &profile())
                .unwrap_err()
                .code,
            "wrong_server"
        );
        let unknown = ctx(
            OwnerRef::Backend {
                server_id: "srv".into(),
                instance_id: "nope".into(),
            },
            Some(binding("nope")),
        );
        assert_eq!(
            validate(&unknown, &config(), &catalog(), &profile()).unwrap_err().code,
            "unknown_instance"
        );
        let stale = BridgeCtx {
            owner: OwnerRef::Backend {
                server_id: "srv".into(),
                instance_id: "backend-1".into(),
            },
            binding: Some(binding("backend-1")),
            catalog_token: Some("rev-0".into()),
        };
        assert_eq!(
            validate(&stale, &config(), &catalog(), &profile()).unwrap_err().code,
            "stale_catalog"
        );
        let wrong_endpoint = ctx(
            OwnerRef::Backend {
                server_id: "srv".into(),
                instance_id: "backend-1".into(),
            },
            Some(BackendBinding {
                endpoint: "mirror".into(),
                instance_id: "backend-1".into(),
            }),
        );
        assert_eq!(
            validate(&wrong_endpoint, &config(), &catalog(), &profile())
                .unwrap_err()
                .code,
            "wrong_endpoint"
        );
    }

    #[test]
    fn client_owner_without_binding_is_local() {
        let owner = OwnerRef::Client {
            instance_id: "client-1".into(),
        };
        assert!(validate(&ctx(owner.clone(), None), &config(), &catalog(), &profile()).is_ok());
        let unknown = ctx(
            OwnerRef::Client {
                instance_id: "nope".into(),
            },
            None,
        );
        assert_eq!(
            validate(&unknown, &config(), &catalog(), &profile()).unwrap_err().code,
            "unknown_instance"
        );
    }

    #[test]
    fn absent_catalog_token_never_authorizes_backend_operations() {
        let local: BridgeCtx = serde_json::from_value(json!({
            "owner": {"source": "client", "instance_id": "client-1"},
            "binding": null,
            "catalog_token": null,
        }))
        .unwrap();
        assert!(local.catalog_token.is_none());
        assert_eq!(
            validate(&local, &config(), &catalog(), &profile()).unwrap_err().code,
            "stale_catalog"
        );
        let backend = BridgeCtx {
            owner: OwnerRef::Backend {
                server_id: "srv".into(),
                instance_id: "backend-1".into(),
            },
            binding: Some(BackendBinding {
                endpoint: "primary".into(),
                instance_id: "backend-1".into(),
            }),
            catalog_token: None,
        };
        assert_eq!(
            validate(&backend, &config(), &catalog(), &profile()).unwrap_err().code,
            "stale_catalog"
        );
    }

    #[test]
    fn client_owner_binding_must_be_declared_in_profile() {
        let owner = OwnerRef::Client {
            instance_id: "client-1".into(),
        };
        let allowed = ctx(
            owner.clone(),
            Some(BackendBinding {
                endpoint: "primary".into(),
                instance_id: "backend-1".into(),
            }),
        );
        assert!(validate(&allowed, &config(), &catalog(), &profile()).is_ok());
        let undeclared = ctx(
            owner,
            Some(BackendBinding {
                endpoint: "primary".into(),
                instance_id: "other".into(),
            }),
        );
        assert_eq!(
            validate(&undeclared, &config(), &catalog(), &profile())
                .unwrap_err()
                .code,
            "binding_not_allowed"
        );
    }
}

use std::path::PathBuf;
use std::sync::Arc;

use crate::client_state::DirLock;
use crate::ui::config::UiConfig;
use crate::ui::controller::Controller;
use crate::ui::drafts::Drafts;
use crate::ui::journal::Journal;

use super::Identity;
use super::paths;

pub struct RemoteSetup {
    pub identity: Identity,
    pub config: UiConfig,
    pub lease: Arc<DirLock>,
}

impl RemoteSetup {
    pub fn controller(&self, profile_json: &str) -> Result<Controller, String> {
        Controller::start_cohort(
            self.config.clone(),
            profile_json,
            self.lease.clone(),
            super::DRAFT_POLICY_JSON.ok_or("Нет правил черновиков")?,
        )
    }
}

pub fn config_path(explicit: Option<&str>, identity: &Identity) -> Result<PathBuf, String> {
    match explicit {
        Some(raw) => Ok(PathBuf::from(raw)),
        None => {
            let home = std::env::var_os("HOME").ok_or("HOME не задан")?;
            let mut path = PathBuf::from(home);
            path.push("Library/Application Support");
            path.push(&identity.application_id);
            path.push("remote.json");
            Ok(path)
        }
    }
}

pub fn startup(config_arg: Option<&str>) -> Result<RemoteSetup, String> {
    if crate::ui::config::text_mode_selected() {
        return Err("SERAFIMA_TEXT_CONFIG выбран в remote-режиме - отказ запуска".into());
    }
    let identity = super::identity()?;
    let root = paths::resources_root().map_err(|e| format!("resources root: {e}"))?;
    let failures = super::verify_at(&root, &identity);
    if !failures.is_empty() {
        return Err(format!("состав пакета: {}", failures.join(", ")));
    }
    let path = config_path(config_arg, &identity)?;
    let config = UiConfig::load_for_product(&path, &identity.profile_id)?;
    let (lease, _) = crate::client_state::open_with_lease(&config.data_dir)?;
    Journal::validate_readonly(&config.data_dir)?;
    Drafts::validate_readonly(&config.data_dir)?;
    Ok(RemoteSetup {
        identity,
        config,
        lease,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_path_uses_application_id() {
        let identity = super::super::manifest::Identity::parse(&format!(
            r#"{{"schema":"serafima.remote-identity/1","bundle_id":"0123456789abcdef0123456789abcdef",
            "product_id":"ui-base","application_id":"dev.serafima.remote.base","product_version":"{}",
            "target":"aarch64-apple-darwin","mode":"remote","profile_id":"ui-base",
            "client_profile_sha256":"{}","registry_sha256":"{}","frontend_input_sha256":"{}","inputs_lock_sha256":"{}"}}"#,
            env!("CARGO_PKG_VERSION"),
            "a".repeat(64),
            "b".repeat(64),
            "c".repeat(64),
            "d".repeat(64)
        ))
        .expect("identity");
        unsafe { std::env::set_var("HOME", "/Users/test") };
        assert_eq!(
            config_path(None, &identity).expect("path"),
            PathBuf::from("/Users/test/Library/Application Support/dev.serafima.remote.base/remote.json")
        );
        assert_eq!(
            config_path(Some("/tmp/x.json"), &identity).expect("path"),
            PathBuf::from("/tmp/x.json")
        );
    }

    #[test]
    fn dev_startup_fails_on_missing_identity() {
        assert!(startup(None).is_err());
        assert!(startup(Some("/tmp/remote.json")).is_err());
    }
}

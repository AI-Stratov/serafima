use std::path::{Path, PathBuf};

use serde_json::{Value, json};

use crate::fake_gateway::{CatalogFixture, Gateway};
use crate::ui::bindings::BridgeCtx;
use crate::ui::controller::Controller;

pub struct Stand {
    pub gateway: Gateway,
    pub state_dir: PathBuf,
    pub data_dir: PathBuf,
}

impl Stand {
    pub fn spawn(tag: &str) -> Stand {
        let base = std::env::temp_dir().join(format!(
            "ui-driver-harness-{tag}-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let state_dir = base.join("state");
        let data_dir = base.join("data");
        let gateway = Gateway::spawn(&state_dir, &data_dir, &CatalogFixture::base());
        Stand {
            gateway,
            state_dir,
            data_dir,
        }
    }

    pub fn start_controller(&self) -> Controller {
        Controller::start(self.gateway.config.clone()).expect("controller start")
    }

    pub fn try_start_controller(&self) -> Result<Controller, String> {
        Controller::start(self.gateway.config.clone())
    }

    pub fn catalog_token(&self, revision: &str) -> String {
        revision.to_string()
    }
}

pub fn backend_ctx(instance_id: &str, catalog_token: &str) -> BridgeCtx {
    BridgeCtx {
        owner: crate::ui::bindings::OwnerRef::Backend {
            server_id: crate::fake_gateway::SERVER_ID.into(),
            instance_id: instance_id.into(),
        },
        binding: Some(crate::ui::bindings::BackendBinding {
            endpoint: "primary".into(),
            instance_id: instance_id.into(),
        }),
        catalog_token: Some(catalog_token.into()),
    }
}

pub fn case_input(text: &str) -> Value {
    json!({"case_text": text})
}

pub async fn wait_for(mut check: impl FnMut() -> bool, timeout: std::time::Duration) -> bool {
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        if check() {
            return true;
        }
        if tokio::time::Instant::now() >= deadline {
            return false;
        }
        tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    }
}

pub fn temp_subdir(parent: &Path, name: &str) -> PathBuf {
    let dir = parent.join(name);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

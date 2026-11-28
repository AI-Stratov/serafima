use serde::Deserialize;
use serde_json::Value;

use crate::ui::controller::Controller;
use crate::ui::draft_policy::{Binding, Policy, strict_json};
use crate::ui::draft_transition::RecoveryInput;
use crate::ui::drafts::Drafts;

pub enum Action {
    List,
    Show,
    Apply,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ShowInput {
    receipt_id: String,
    source_sha256: String,
}

pub fn run(config_arg: Option<&str>, action: Action, input: &[u8]) -> Result<Value, String> {
    let setup = super::config::startup(config_arg)?;
    let profile = super::embedded_client_profile().ok_or("Нет профиля приложения")?;
    let raw = super::DRAFT_POLICY_JSON.ok_or("Нет правил черновиков")?;
    let policy = Policy::parse(raw, profile)?;
    let _store = Controller::prepare_text(&setup.config, true)?;
    let mut drafts = Drafts::prepare_cohort(
        &setup.config.data_dir,
        Binding::from_config(&setup.config),
        raw,
        &policy,
    )?;
    match action {
        Action::List => drafts.recovery_list(raw, &policy),
        Action::Show => {
            let input: ShowInput =
                serde_json::from_value(strict_json(input)?).map_err(|_| "Некорректный выбор источника черновика")?;
            serde_json::to_value(drafts.recovery_show(&input.receipt_id, &input.source_sha256)?)
                .map_err(|_| "Не удалось прочитать выбранный черновик".into())
        }
        Action::Apply => {
            let input: RecoveryInput =
                serde_json::from_value(strict_json(input)?).map_err(|_| "Некорректное решение о восстановлении")?;
            serde_json::to_value(drafts.recover(&input, raw, &policy)?)
                .map_err(|_| "Не удалось подтвердить восстановление".into())
        }
    }
}

use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use super::config::UiConfig;
use super::drafts::DraftKey;

pub const COHORT: &str = "surface-identity.v2";
pub const MIN_NATIVE_VERSION: &str = "0.1.1";

pub fn sha256(bytes: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, bytes)
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

pub fn digest(value: &impl Serialize) -> Result<String, String> {
    serde_json::to_vec(value)
        .map(|bytes| sha256(&bytes))
        .map_err(|error| error.to_string())
}

pub fn strict_json(bytes: &[u8]) -> Result<serde_json::Value, String> {
    struct Unique(serde_json::Value);
    impl<'de> Deserialize<'de> for Unique {
        fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
            struct Visitor;
            impl<'de> serde::de::Visitor<'de> for Visitor {
                type Value = Unique;
                fn expecting(&self, formatter: &mut std::fmt::Formatter) -> std::fmt::Result {
                    formatter.write_str("unique JSON")
                }
                fn visit_bool<E: serde::de::Error>(self, value: bool) -> Result<Unique, E> {
                    Ok(Unique(value.into()))
                }
                fn visit_i64<E: serde::de::Error>(self, value: i64) -> Result<Unique, E> {
                    Ok(Unique(value.into()))
                }
                fn visit_u64<E: serde::de::Error>(self, value: u64) -> Result<Unique, E> {
                    Ok(Unique(value.into()))
                }
                fn visit_f64<E: serde::de::Error>(self, value: f64) -> Result<Unique, E> {
                    serde_json::Number::from_f64(value)
                        .map(|number| Unique(number.into()))
                        .ok_or_else(|| E::custom("nonfinite JSON"))
                }
                fn visit_str<E: serde::de::Error>(self, value: &str) -> Result<Unique, E> {
                    Ok(Unique(value.into()))
                }
                fn visit_string<E: serde::de::Error>(self, value: String) -> Result<Unique, E> {
                    Ok(Unique(value.into()))
                }
                fn visit_unit<E: serde::de::Error>(self) -> Result<Unique, E> {
                    Ok(Unique(serde_json::Value::Null))
                }
                fn visit_seq<A: serde::de::SeqAccess<'de>>(self, mut values: A) -> Result<Unique, A::Error> {
                    let mut result = Vec::new();
                    while let Some(value) = values.next_element::<Unique>()? {
                        result.push(value.0);
                    }
                    Ok(Unique(result.into()))
                }
                fn visit_map<A: serde::de::MapAccess<'de>>(self, mut values: A) -> Result<Unique, A::Error> {
                    let mut result = serde_json::Map::new();
                    while let Some(key) = values.next_key::<String>()? {
                        if result.contains_key(&key) {
                            return Err(serde::de::Error::custom("duplicate JSON key"));
                        }
                        result.insert(key, values.next_value::<Unique>()?.0);
                    }
                    Ok(Unique(result.into()))
                }
            }
            deserializer.deserialize_any(Visitor)
        }
    }
    serde_json::from_slice::<Unique>(bytes)
        .map(|unique| unique.0)
        .map_err(|_| "Некорректный JSON черновиков".into())
}

pub fn is_hash(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

pub fn version_at_least(value: &str, minimum: &str) -> bool {
    fn parse(value: &str) -> Option<[u32; 3]> {
        let parts = value
            .split('.')
            .map(|part| {
                if part.is_empty()
                    || !part.bytes().all(|byte| byte.is_ascii_digit())
                    || (part.len() > 1 && part.starts_with('0'))
                {
                    return None;
                }
                part.parse::<u32>().ok()
            })
            .collect::<Option<Vec<_>>>()?;
        parts.try_into().ok()
    }
    matches!((parse(value), parse(minimum)), (Some(value), Some(minimum)) if value >= minimum)
}

pub fn supported_native_minimum(minimum: &str, schema_floor: &str) -> bool {
    version_at_least(minimum, schema_floor) && version_at_least(env!("CARGO_PKG_VERSION"), minimum)
}

fn atom(value: &str) -> bool {
    !value.is_empty() && !value.chars().any(char::is_control)
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    pub server_id: String,
    pub certificate_pin: String,
    pub profile_id: String,
}

impl Binding {
    pub fn from_config(config: &UiConfig) -> Self {
        Self {
            server_id: config.server_id.clone(),
            certificate_pin: config
                .fingerprint
                .chars()
                .filter(char::is_ascii_hexdigit)
                .collect::<String>()
                .to_ascii_uppercase(),
            profile_id: config.product_profile_id.clone(),
        }
    }

    pub fn validate(&self) -> Result<(), String> {
        if !atom(&self.server_id)
            || !atom(&self.profile_id)
            || self.certificate_pin.len() != 64
            || !self
                .certificate_pin
                .bytes()
                .all(|byte| byte.is_ascii_digit() || (b'A'..=b'F').contains(&byte))
        {
            return Err("Некорректная область черновиков".into());
        }
        Ok(())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "source", rename_all = "snake_case", deny_unknown_fields)]
pub enum Owner {
    Client { instance_id: String },
}

impl Owner {
    pub fn group(&self) -> String {
        match self {
            Self::Client { instance_id } => format!("client:{instance_id}"),
        }
    }

    fn instance_id(&self) -> &str {
        match self {
            Self::Client { instance_id } => instance_id,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Module {
    pub module_id: String,
    pub version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rule {
    pub owner: Owner,
    pub context_contract: String,
    pub legacy_surface: String,
    pub surface: String,
    pub scope_prefix: Option<String>,
    pub scope_exact: Option<String>,
}

impl Rule {
    fn scope_matches(&self, scope: &str) -> bool {
        self.scope_exact.as_ref().is_some_and(|exact| exact == scope)
            || self
                .scope_prefix
                .as_ref()
                .is_some_and(|prefix| scope.starts_with(prefix))
    }

    pub fn matches(&self, key: &DraftKey) -> bool {
        key.owner == self.owner.group()
            && key.context_contract == self.context_contract
            && key.surface == format!("surface:{}", self.legacy_surface)
            && self.scope_matches(&key.scope_key)
    }

    pub fn target(&self, source: &DraftKey) -> DraftKey {
        DraftKey {
            surface: format!("surface:{}", self.surface),
            ..source.clone()
        }
    }

    fn overlaps(&self, other: &Self) -> bool {
        if self.owner != other.owner
            || self.context_contract != other.context_contract
            || self.legacy_surface != other.legacy_surface
        {
            return false;
        }
        match (
            &self.scope_exact,
            &self.scope_prefix,
            &other.scope_exact,
            &other.scope_prefix,
        ) {
            (Some(left), _, Some(right), _) => left == right,
            (Some(exact), _, _, Some(prefix)) | (_, Some(prefix), Some(exact), _) => exact.starts_with(prefix),
            (_, Some(left), _, Some(right)) => left.starts_with(right) || right.starts_with(left),
            _ => true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CrossRule {
    pub owner: Owner,
    pub source_context_contract: String,
    pub source_surfaces: Vec<String>,
    pub target_context_contract: String,
    pub target_surface: String,
    pub scope_prefix: String,
    pub mode: String,
}

impl CrossRule {
    pub fn matches(&self, key: &DraftKey) -> bool {
        key.owner == self.owner.group()
            && key.context_contract == self.source_context_contract
            && self
                .source_surfaces
                .iter()
                .any(|surface| key.surface == format!("surface:{surface}"))
            && key.scope_key.starts_with(&self.scope_prefix)
    }

    pub fn target(&self, source: &DraftKey) -> DraftKey {
        DraftKey {
            context_contract: self.target_context_contract.clone(),
            surface: format!("surface:{}", self.target_surface),
            ..source.clone()
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    pub schema: String,
    pub cohort: String,
    pub min_native_version: String,
    pub client_profile_sha256: String,
    pub modules: Vec<Module>,
    pub rules: Vec<Rule>,
    pub cross_context: Vec<CrossRule>,
}

impl Policy {
    #[cfg(test)]
    pub fn parse(raw: &str, profile: &str) -> Result<Self, String> {
        let policy: Self = serde_json::from_value(strict_json(raw.as_bytes())?)
            .map_err(|_| "Некорректные правила перехода черновиков")?;
        policy.validate()?;
        if policy.client_profile_sha256 != sha256(profile.as_bytes()) {
            return Err("Правила черновиков относятся к другому профилю".into());
        }
        let profile: serde_json::Value =
            serde_json::from_str(profile).map_err(|_| "Некорректный профиль приложения")?;
        let instances = profile
            .get("client_instances")
            .and_then(serde_json::Value::as_array)
            .ok_or("Нет владельцев черновиков в профиле")?;
        for owner in policy
            .rules
            .iter()
            .map(|rule| &rule.owner)
            .chain(policy.cross_context.iter().map(|rule| &rule.owner))
        {
            if !instances.iter().any(|instance| {
                instance.get("instance_id").and_then(serde_json::Value::as_str) == Some(owner.instance_id())
            }) {
                return Err("Владелец правил черновиков отсутствует в профиле".into());
            }
        }
        Ok(policy)
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.schema != "serafima.draft-policy/1"
            || self.cohort != COHORT
            || !supported_native_minimum(&self.min_native_version, MIN_NATIVE_VERSION)
            || !is_hash(&self.client_profile_sha256)
        {
            return Err("Версия правил черновиков не поддерживается".into());
        }
        let mut modules = BTreeSet::new();
        for module in &self.modules {
            if !atom(&module.module_id) || !atom(&module.version) || !modules.insert(module.module_id.clone()) {
                return Err("Некорректный состав правил черновиков".into());
            }
            let minimum = match module.module_id.as_str() {
                "assistant-ui" => Some("0.1.3"),
                "workspace-ui" => Some("0.1.2"),
                _ => None,
            };
            if minimum.is_some_and(|minimum| !version_at_least(&module.version, minimum)) {
                return Err("Интерфейс не поддерживает переход черновиков".into());
            }
        }
        if self
            .modules
            .windows(2)
            .any(|pair| pair[0].module_id >= pair[1].module_id)
        {
            return Err("Состав правил черновиков не упорядочен".into());
        }
        for (index, rule) in self.rules.iter().enumerate() {
            if !atom(rule.owner.instance_id())
                || !atom(&rule.context_contract)
                || !rule.legacy_surface.is_empty()
                || !atom(&rule.surface)
                || rule.scope_exact.is_some() == rule.scope_prefix.is_some()
                || rule.scope_exact.as_ref().is_some_and(|scope| !atom(scope))
                || rule.scope_prefix.as_ref().is_some_and(|scope| !atom(scope))
            {
                return Err("Некорректное правило перехода черновиков".into());
            }
            if self.rules[index + 1..].iter().any(|other| rule.overlaps(other)) {
                return Err("Неоднозначное правило перехода черновиков".into());
            }
        }
        let mut cross = BTreeSet::new();
        for (index, rule) in self.cross_context.iter().enumerate() {
            let key = serde_json::to_string(rule).map_err(|error| error.to_string())?;
            if !cross.insert(key)
                || !atom(rule.owner.instance_id())
                || !atom(&rule.source_context_contract)
                || !atom(&rule.target_context_contract)
                || !atom(&rule.target_surface)
                || !atom(&rule.scope_prefix)
                || rule.mode != "explicit_recovery"
                || rule.source_surfaces.is_empty()
                || rule.source_context_contract == rule.target_context_contract
                || rule.source_surfaces.iter().collect::<BTreeSet<_>>().len() != rule.source_surfaces.len()
                || rule
                    .source_surfaces
                    .iter()
                    .any(|surface| surface.chars().any(char::is_control))
            {
                return Err("Некорректное правило восстановления черновиков".into());
            }
            if self.cross_context[index + 1..].iter().any(|other| {
                rule.owner == other.owner
                    && rule.source_context_contract == other.source_context_contract
                    && (rule.scope_prefix.starts_with(&other.scope_prefix)
                        || other.scope_prefix.starts_with(&rule.scope_prefix))
                    && rule
                        .source_surfaces
                        .iter()
                        .any(|surface| other.source_surfaces.contains(surface))
            }) {
                return Err("Неоднозначное правило восстановления черновиков".into());
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn current_native_loads_higher_policy_minimum_without_accepting_future_or_downgraded_schema() {
        let profile = r#"{"client_instances":[]}"#;
        let mut raw = serde_json::json!({
            "schema":"serafima.draft-policy/1", "cohort":COHORT,
            "min_native_version":"0.1.3", "client_profile_sha256":sha256(profile.as_bytes()),
            "modules":[], "rules":[], "cross_context":[]
        });
        assert!(Policy::parse(&raw.to_string(), profile).is_ok());
        raw["min_native_version"] = serde_json::json!(env!("CARGO_PKG_VERSION"));
        assert!(Policy::parse(&raw.to_string(), profile).is_ok());
        for minimum in ["999.0.0", "0.1.0", "0.01.3", "0.1.3-beta"] {
            raw["min_native_version"] = serde_json::json!(minimum);
            assert!(Policy::parse(&raw.to_string(), profile).is_err(), "{minimum}");
        }
        raw["min_native_version"] = serde_json::json!("0.1.1");
        assert!(Policy::parse(&raw.to_string(), profile).is_ok());
    }
}

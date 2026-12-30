//! Контракт закрытого канала Credential V2.

use std::collections::HashSet;
use std::fmt::Write;

use ring::rand::{SecureRandom, SystemRandom};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use super::UiError;
use super::bindings::{BridgeCtx, OwnerRef};

fn sha256(bytes: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, bytes)
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn strict_json(bytes: &[u8]) -> Result<Value, String> {
    struct Unique(Value);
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
                    Ok(Unique(Value::Null))
                }
                fn visit_seq<A: serde::de::SeqAccess<'de>>(
                    self,
                    mut values: A,
                ) -> Result<Unique, A::Error> {
                    let mut result = Vec::new();
                    while let Some(value) = values.next_element::<Unique>()? {
                        result.push(value.0);
                    }
                    Ok(Unique(result.into()))
                }
                fn visit_map<A: serde::de::MapAccess<'de>>(
                    self,
                    mut values: A,
                ) -> Result<Unique, A::Error> {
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
        .map_err(|_| "Некорректный JSON".into())
}

pub const WIRE_MUTATE: &str = "credentials.mutate.v2";
pub const WIRE_RECEIPT: &str = "credentials.receipt.v2";
const PROTOCOL: &str = "credential.v2";
const POLICY_SCHEMA: &str = "serafima.credential-policy/2";
const MAX_GRANTS: usize = 64;
pub const MIN_NATIVE_VERSION: &str = "0.1.5";

#[derive(Debug, Copy, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Operation {
    Replace,
    Remove,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Descriptor {
    // Сериализация сохраняет лексикографический порядок ключей.
    capability_id: String,
    instance_id: String,
    max_secret_bytes: usize,
    operations: Vec<Operation>,
    protocol: String,
}

impl Descriptor {
    fn validate(&self) -> bool {
        self.protocol == PROTOCOL
            && identifier(&self.instance_id, false)
            && identifier(&self.capability_id, true)
            && (1..=16_384).contains(&self.max_secret_bytes)
            && matches!(
                self.operations.as_slice(),
                [Operation::Replace] | [Operation::Remove] | [Operation::Replace, Operation::Remove]
            )
    }

    fn hash(&self) -> Result<String, UiError> {
        let bytes = serde_json::to_vec(self).map_err(|_| policy_error())?;
        Ok(sha256(&bytes))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Grant {
    client_instance_id: String,
    module_id: String,
    binding_alias: String,
    descriptor: Descriptor,
}

struct VerifiedGrant {
    grant: Grant,
    capability_sha256: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SealedPolicy {
    schema: String,
    client_profile_sha256: String,
    grants: Vec<Grant>,
}

#[derive(Default)]
pub struct Policy {
    grants: Vec<VerifiedGrant>,
}

impl Policy {
    pub fn parse(raw_policy: &str, raw_profile: &str) -> Result<Self, UiError> {
        let sealed = strict_json(raw_policy.as_bytes()).map_err(|_| policy_error())?;
        let sealed: SealedPolicy = serde_json::from_value(sealed).map_err(|_| policy_error())?;
        if sealed.schema != POLICY_SCHEMA
            || sealed.client_profile_sha256 != sha256(raw_profile.as_bytes())
            || !(1..=MAX_GRANTS).contains(&sealed.grants.len())
        {
            return Err(policy_error());
        }
        let profile = strict_json(raw_profile.as_bytes()).map_err(|_| policy_error())?;
        let instances = profile
            .get("client_instances")
            .and_then(Value::as_array)
            .ok_or_else(policy_error)?;
        let mut seen = HashSet::new();
        let mut grants = Vec::with_capacity(sealed.grants.len());
        for grant in sealed.grants {
            if !grant.descriptor.validate()
                || !profile_name(&grant.client_instance_id)
                || !profile_name(&grant.module_id)
                || !profile_name(&grant.binding_alias)
                || !seen.insert((
                    grant.client_instance_id.clone(),
                    grant.binding_alias.clone(),
                    grant.descriptor.capability_id.clone(),
                ))
            {
                return Err(policy_error());
            }
            let mut owners = instances
                .iter()
                .filter(|instance| instance["instance_id"].as_str() == Some(grant.client_instance_id.as_str()));
            let owner = owners.next().ok_or_else(policy_error)?;
            let binding = owner["bindings"]
                .get(&grant.binding_alias)
                .and_then(Value::as_object)
                .ok_or_else(policy_error)?;
            if owners.next().is_some()
                || owner["module_id"].as_str() != Some(grant.module_id.as_str())
                || binding.len() != 2
                || binding.get("endpoint").and_then(Value::as_str) != Some("primary")
                || binding.get("instance_id").and_then(Value::as_str) != Some(grant.descriptor.instance_id.as_str())
            {
                return Err(policy_error());
            }
            let capability_sha256 = grant.descriptor.hash()?;
            grants.push(VerifiedGrant {
                grant,
                capability_sha256,
            });
        }
        Ok(Self { grants })
    }

    pub fn has_grants(&self) -> bool {
        !self.grants.is_empty()
    }

    fn select(&self, ctx: &BridgeCtx, binding_alias: &str, capability_id: &str) -> Result<&VerifiedGrant, UiError> {
        let (OwnerRef::Client { instance_id }, Some(binding)) = (&ctx.owner, &ctx.binding) else {
            return Err(forbidden());
        };
        self.grants
            .iter()
            .find(|checked| {
                checked.grant.client_instance_id == *instance_id
                    && checked.grant.binding_alias == binding_alias
                    && checked.grant.descriptor.capability_id == capability_id
                    && checked.grant.descriptor.instance_id == binding.instance_id
                    && binding.endpoint == "primary"
            })
            .ok_or_else(forbidden)
    }

    pub fn mutation(&self, ctx: &BridgeCtx, input: Value) -> Result<MutationRequest, UiError> {
        let input: MutationInput = serde_json::from_value(input).map_err(|_| invalid_input())?;
        if !profile_name(&input.binding_alias)
            || !identifier(&input.capability_id, true)
            || !revision(&input.expected_revision)
        {
            return Err(invalid_input());
        }
        let grant = self.select(ctx, &input.binding_alias, &input.capability_id)?;
        if !grant.grant.descriptor.operations.contains(&input.operation) {
            return Err(forbidden());
        }
        let valid_secret = match (&input.operation, &input.secret) {
            (Operation::Replace, Value::String(secret)) => {
                !secret.is_empty() && secret.len() <= grant.grant.descriptor.max_secret_bytes
            }
            (Operation::Remove, Value::Null) => true,
            _ => false,
        };
        if !valid_secret {
            return Err(invalid_input());
        }
        let target = RequestTarget::new(grant, new_request_id()?);
        let wire = json!({
            "instance_id": target.instance_id,
            "capability_sha256": target.capability_sha256,
            "request_id": target.request_id,
            "expected_revision": input.expected_revision,
            "operation": input.operation,
            "secret": input.secret,
        });
        Ok(MutationRequest {
            target,
            operation: input.operation,
            wire,
        })
    }

    pub fn lookup(&self, ctx: &BridgeCtx, input: Value) -> Result<LookupRequest, UiError> {
        let input: LookupInput = serde_json::from_value(input).map_err(|_| invalid_input())?;
        if !profile_name(&input.binding_alias) || !identifier(&input.capability_id, true) || !uuid4(&input.request_id) {
            return Err(invalid_input());
        }
        let grant = self.select(ctx, &input.binding_alias, &input.capability_id)?;
        let target = RequestTarget::new(grant, input.request_id);
        let wire = json!({
            "instance_id": target.instance_id,
            "capability_sha256": target.capability_sha256,
            "request_id": target.request_id,
        });
        Ok(LookupRequest {
            target,
            operations: grant.grant.descriptor.operations.clone(),
            wire,
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MutationInput {
    binding_alias: String,
    capability_id: String,
    operation: Operation,
    expected_revision: String,
    secret: Value,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LookupInput {
    binding_alias: String,
    capability_id: String,
    request_id: String,
}

struct RequestTarget {
    feature: String,
    instance_id: String,
    capability_sha256: String,
    request_id: String,
}

impl RequestTarget {
    fn new(grant: &VerifiedGrant, request_id: String) -> Self {
        Self {
            feature: format!("{PROTOCOL}.{}", grant.capability_sha256),
            instance_id: grant.grant.descriptor.instance_id.clone(),
            capability_sha256: grant.capability_sha256.clone(),
            request_id,
        }
    }

    fn receipt(&self, value: Value, accepted_operations: &[Operation]) -> Result<MutationReceipt, UiError> {
        let receipt: MutationReceipt = serde_json::from_value(value).map_err(|_| unknown_outcome())?;
        if receipt.request_id != self.request_id
            || receipt.instance_id != self.instance_id
            || receipt.capability_sha256 != self.capability_sha256
            || !accepted_operations.contains(&receipt.operation)
            || !revision(&receipt.resource_revision)
            || receipt.configured != (receipt.operation == Operation::Replace)
        {
            return Err(unknown_outcome());
        }
        Ok(receipt)
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct MutationReceipt {
    request_id: String,
    instance_id: String,
    capability_sha256: String,
    operation: Operation,
    resource_revision: String,
    configured: bool,
    changed: bool,
}

pub struct MutationRequest {
    target: RequestTarget,
    operation: Operation,
    wire: Value,
}

impl MutationRequest {
    pub fn feature(&self) -> &str {
        &self.target.feature
    }

    pub fn instance_id(&self) -> &str {
        &self.target.instance_id
    }

    pub fn request_id(&self) -> &str {
        &self.target.request_id
    }

    pub fn take_wire(&mut self) -> Value {
        std::mem::take(&mut self.wire)
    }

    pub fn receipt(&self, value: Value) -> Result<Value, UiError> {
        let receipt = self.target.receipt(value, &[self.operation])?;
        serde_json::to_value(receipt).map_err(|_| unknown_outcome())
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum LookupStatus {
    Found,
    NotRecorded,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct LookupReceipt {
    status: LookupStatus,
    receipt: Value,
}

pub struct LookupRequest {
    target: RequestTarget,
    operations: Vec<Operation>,
    wire: Value,
}

impl LookupRequest {
    pub fn feature(&self) -> &str {
        &self.target.feature
    }

    pub fn instance_id(&self) -> &str {
        &self.target.instance_id
    }

    pub fn request_id(&self) -> &str {
        &self.target.request_id
    }

    pub fn take_wire(&mut self) -> Value {
        std::mem::take(&mut self.wire)
    }

    pub fn receipt(&self, value: Value) -> Result<Value, UiError> {
        let value: LookupReceipt = serde_json::from_value(value).map_err(|_| unknown_outcome())?;
        match (value.status, value.receipt) {
            (LookupStatus::NotRecorded, Value::Null) => Ok(json!({"status":"not_recorded","receipt":null})),
            (LookupStatus::Found, receipt) => {
                let receipt = self.target.receipt(receipt, &self.operations)?;
                Ok(json!({"status":"found","receipt":receipt}))
            }
            _ => Err(unknown_outcome()),
        }
    }
}

fn identifier(value: &str, dot: bool) -> bool {
    let mut chars = value.bytes();
    value.len() <= 64
        && chars.next().is_some_and(|byte| byte.is_ascii_lowercase())
        && chars.all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || matches!(byte, b'_' | b'-') || (dot && byte == b'.')
        })
}

fn profile_name(value: &str) -> bool {
    !value.is_empty() && value.len() <= 128 && !value.chars().any(char::is_control)
}

fn revision(value: &str) -> bool {
    let mut chars = value.bytes();
    value.len() <= 14
        && chars.next().is_some_and(|byte| byte.is_ascii_lowercase())
        && chars.next().is_some_and(|byte| matches!(byte, b'1'..=b'9'))
        && chars.all(|byte| byte.is_ascii_digit())
}

fn uuid4(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 36
        && bytes[14] == b'4'
        && matches!(bytes[19], b'8' | b'9' | b'a' | b'b')
        && bytes.iter().enumerate().all(|(index, byte)| match index {
            8 | 13 | 18 | 23 => *byte == b'-',
            _ => byte.is_ascii_digit() || matches!(byte, b'a'..=b'f'),
        })
}

fn new_request_id() -> Result<String, UiError> {
    let mut bytes = [0; 16];
    SystemRandom::new()
        .fill(&mut bytes)
        .map_err(|_| UiError::new("unavailable", "Не удалось подготовить изменение подключения"))?;
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    let mut id = String::with_capacity(36);
    for (index, byte) in bytes.iter().enumerate() {
        if matches!(index, 4 | 6 | 8 | 10) {
            id.push('-');
        }
        let _ = write!(id, "{byte:02x}");
    }
    Ok(id)
}

fn policy_error() -> UiError {
    UiError::new(
        "invalid_credential_policy",
        "Некорректные правила настройки подключений",
    )
}

fn forbidden() -> UiError {
    UiError::new("credential_forbidden", "Настройка этого подключения недоступна")
}

fn invalid_input() -> UiError {
    UiError::new("bad_request", "Проверь данные подключения")
}

fn unknown_outcome() -> UiError {
    UiError::new(
        "outcome_unknown",
        "Не удалось подтвердить изменение подключения. Проверь его состояние",
    )
}

pub fn safe_error(error: UiError, write_attempted: bool) -> UiError {
    if !write_attempted && error.code == "stale_catalog" {
        return UiError::new("stale_catalog", "Обнови каталог подключений");
    }
    super::credentials::safe_error(error, write_attempted)
}

pub(crate) fn direct_mutation(
    instance_id: &str,
    capability_id: &str,
    max_secret_bytes: usize,
    operation: Operation,
    expected_revision: &str,
    secret: Option<String>,
) -> Result<MutationRequest, UiError> {
    if !identifier(instance_id, false) || !identifier(capability_id, true) || !revision(expected_revision) {
        return Err(invalid_input());
    }
    let descriptor = Descriptor {
        capability_id: capability_id.to_string(),
        instance_id: instance_id.to_string(),
        max_secret_bytes,
        operations: vec![Operation::Replace, Operation::Remove],
        protocol: PROTOCOL.to_string(),
    };
    if !descriptor.validate() {
        return Err(invalid_input());
    }
    let secret_wire = match (operation, secret) {
        (Operation::Replace, Some(value)) if !value.is_empty() && value.len() <= max_secret_bytes => {
            Value::String(value)
        }
        (Operation::Remove, None) => Value::Null,
        _ => return Err(invalid_input()),
    };
    let capability_sha256 = descriptor.hash()?;
    let target = RequestTarget {
        feature: format!("{PROTOCOL}.{capability_sha256}"),
        instance_id: descriptor.instance_id,
        capability_sha256,
        request_id: new_request_id()?,
    };
    let wire = json!({
        "instance_id": target.instance_id,
        "capability_sha256": target.capability_sha256,
        "request_id": target.request_id,
        "expected_revision": expected_revision,
        "operation": operation,
        "secret": secret_wire,
    });
    Ok(MutationRequest {
        target,
        operation,
        wire,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::bindings::BackendBinding;

    const GOLDEN: &str = "04fc3cc85b9ffc3be60ba28b4b4aab3d7a83974d871fedcffaf4b59ed6249179";
    const EXAMPLE_ID: &str = "12345678-9abc-4def-8123-456789abcdef";
    const CANARY: &str = "synthetic-not-for-echo";

    fn profile() -> String {
        json!({
            "client_instances": [
                {
                    "instance_id":"fixture_a",
                    "module_id":"fixture-ui",
                    "bindings":{
                        "token":{"endpoint":"primary","instance_id":"second_connector"},
                        "other":{"endpoint":"primary","instance_id":"second_connector"}
                    }
                },
                {
                    "instance_id":"fixture_b",
                    "module_id":"fixture-ui",
                    "bindings":{"token":{"endpoint":"primary","instance_id":"second_connector"}}
                }
            ]
        })
        .to_string()
    }

    fn grant() -> Value {
        json!({
            "client_instance_id":"fixture_a","module_id":"fixture-ui","binding_alias":"token",
            "descriptor":{
                "protocol":"credential.v2","instance_id":"second_connector","capability_id":"auth.token",
                "max_secret_bytes":32,"operations":["replace","remove"]
            }
        })
    }

    fn parse(grants: Vec<Value>, profile: &str) -> Result<Policy, UiError> {
        Policy::parse(
            &json!({"schema":POLICY_SCHEMA,"client_profile_sha256":sha256(profile.as_bytes()),"grants":grants})
                .to_string(),
            profile,
        )
    }

    fn policy() -> Policy {
        parse(vec![grant()], &profile()).unwrap()
    }

    fn context() -> BridgeCtx {
        BridgeCtx {
            owner: OwnerRef::Client {
                instance_id: "fixture_a".into(),
            },
            binding: Some(BackendBinding {
                endpoint: "primary".into(),
                instance_id: "second_connector".into(),
            }),
            catalog_token: Some("catalog".into()),
        }
    }

    fn mutation() -> Value {
        json!({
            "binding_alias":"token","capability_id":"auth.token","operation":"replace",
            "expected_revision":"z1234567890123","secret":CANARY,
        })
    }

    fn lookup(id: &str) -> Value {
        json!({"binding_alias":"token","capability_id":"auth.token","request_id":id})
    }

    fn receipt(request_id: &str) -> Value {
        json!({
            "request_id":request_id,"instance_id":"second_connector","capability_sha256":GOLDEN,
            "operation":"replace","resource_revision":"z2","configured":true,"changed":true
        })
    }

    #[test]
    fn canonical_descriptor_golden_native_uuid4_and_exact_wire() {
        let policy = policy();
        let ctx = context();
        let mut request = policy.mutation(&ctx, mutation()).unwrap();
        assert!(policy.has_grants());
        assert_eq!(request.feature(), format!("credential.v2.{GOLDEN}"));
        assert_eq!(request.instance_id(), "second_connector");
        let id = request.request_id().to_string();
        assert!(uuid4(&id));
        assert_ne!(policy.mutation(&ctx, mutation()).unwrap().request_id(), id);
        assert_eq!(
            request.take_wire(),
            json!({
                "instance_id":"second_connector","capability_sha256":GOLDEN,"request_id":id,
                "expected_revision":"z1234567890123","operation":"replace","secret":CANARY
            })
        );
        assert!(request.take_wire().is_null());
        assert_eq!(request.receipt(receipt(&id)).unwrap(), receipt(&id));

        let mut request = policy.lookup(&ctx, lookup(&id)).unwrap();
        assert_eq!(request.feature(), format!("credential.v2.{GOLDEN}"));
        assert_eq!(request.request_id(), id);
        assert_eq!(request.instance_id(), "second_connector");
        assert_eq!(
            request.take_wire(),
            json!({"instance_id":"second_connector","capability_sha256":GOLDEN,"request_id":id})
        );
    }

    #[test]
    fn authorization_requires_same_client_alias_capability_and_primary_binding() {
        let policy = policy();
        let mut ctx = context();
        let mut input = mutation();
        input["binding_alias"] = json!("other");
        assert_eq!(policy.mutation(&ctx, input).err().unwrap().code, "credential_forbidden");
        let mut input = mutation();
        input["capability_id"] = json!("auth.different");
        assert!(policy.mutation(&ctx, input).is_err());
        ctx.owner = OwnerRef::Client {
            instance_id: "fixture_b".into(),
        };
        assert!(policy.mutation(&ctx, mutation()).is_err());
        assert!(policy.lookup(&ctx, lookup(EXAMPLE_ID)).is_err());
        ctx.owner = OwnerRef::Backend {
            server_id: "primary".into(),
            instance_id: "fixture_a".into(),
        };
        assert!(policy.mutation(&ctx, mutation()).is_err());
        let mut ctx = context();
        ctx.binding.as_mut().unwrap().endpoint = "external".into();
        assert!(policy.mutation(&ctx, mutation()).is_err());
        ctx.binding = None;
        assert!(policy.lookup(&ctx, lookup(EXAMPLE_ID)).is_err());
        assert!(!Policy::default().has_grants());
        assert!(Policy::default().mutation(&context(), mutation()).is_err());
    }

    #[test]
    fn grants_must_match_the_unique_sealed_profile_and_closed_descriptor() {
        let profile = profile();
        for (field, value) in [
            ("module_id", json!("fixture-mismatch")),
            ("binding_alias", json!("unknown")),
            ("client_instance_id", json!("missing")),
            ("unknown", json!(CANARY)),
        ] {
            let mut invalid = grant();
            invalid[field] = value;
            assert_eq!(
                parse(vec![invalid], &profile).err().unwrap().code,
                "invalid_credential_policy"
            );
        }
        for (field, value) in [
            ("protocol", json!("credential.v3")),
            ("instance_id", json!("second.connector")),
            ("capability_id", json!("UpperCase")),
            ("operations", json!([])),
            ("operations", json!(["remove", "replace"])),
            ("operations", json!(["replace", "replace"])),
            ("max_secret_bytes", json!(0)),
            ("max_secret_bytes", json!(16385)),
            ("max_secret_bytes", json!(true)),
            ("extra", json!(CANARY)),
        ] {
            let mut invalid = grant();
            invalid["descriptor"][field] = value;
            assert!(parse(vec![invalid], &profile).is_err());
        }
        assert!(parse(vec![grant(), grant()], &profile).is_err());
        let duplicate_owner = profile.replace("fixture_b", "fixture_a");
        assert!(parse(vec![grant()], &duplicate_owner).is_err());
        let duplicate_key = profile.replace("\"module_id\":", "\"module_id\":\"duplicate\",\"module_id\":");
        assert!(parse(vec![grant()], &duplicate_key).is_err());
        assert!(parse(vec![grant()], &profile.replace("primary", "external")).is_err());
        let raw = json!({"schema":POLICY_SCHEMA,"client_profile_sha256":"0".repeat(64),"grants":[grant()]}).to_string();
        assert!(Policy::parse(&raw, &profile).is_err());
    }

    #[test]
    fn mutation_input_requires_required_fields_operation_and_utf8_byte_bound() {
        let policy = policy();
        let ctx = context();
        for (field, value) in [
            ("secret", json!(null)),
            ("secret", json!("")),
            ("secret", json!("🔐".repeat(9))),
            ("secret", json!({"private":CANARY})),
            ("operation", json!("unknown")),
            ("expected_revision", json!("zz1")),
            ("expected_revision", json!("z0")),
            ("expected_revision", json!("z12345678901234")),
            ("expected_revision", json!("Z1")),
            ("request_id", json!(EXAMPLE_ID)),
            ("unknown", json!(CANARY)),
        ] {
            let mut input = mutation();
            input[field] = value;
            let error = policy.mutation(&ctx, input).err().unwrap();
            assert_eq!(error.code, "bad_request");
            assert!(!error.message.contains(CANARY));
        }
        let mut input = mutation();
        input["secret"] = json!("🔐".repeat(8));
        assert!(policy.mutation(&ctx, input.clone()).is_ok());
        input["operation"] = json!("remove");
        assert!(policy.mutation(&ctx, input.clone()).is_err());
        input.as_object_mut().unwrap().remove("secret");
        assert!(policy.mutation(&ctx, input.clone()).is_err());
        input["secret"] = Value::Null;
        assert!(policy.mutation(&ctx, input.clone()).is_ok());

        let mut only_replace = grant();
        only_replace["descriptor"]["operations"] = json!(["replace"]);
        let policy = parse(vec![only_replace], &profile()).unwrap();
        assert_eq!(policy.mutation(&ctx, input).err().unwrap().code, "credential_forbidden");
    }

    #[test]
    fn only_exact_receipts_with_matching_route_and_operation_are_returned() {
        let policy = policy();
        let ctx = context();
        let request = policy.mutation(&ctx, mutation()).unwrap();
        let valid = receipt(request.request_id());
        for (field, value) in [
            ("request_id", json!(EXAMPLE_ID)),
            ("instance_id", json!(CANARY)),
            ("capability_sha256", json!("0".repeat(64))),
            ("operation", json!("remove")),
            ("resource_revision", json!(CANARY)),
            ("configured", json!(false)),
            ("changed", json!(CANARY)),
            ("secret", json!(CANARY)),
        ] {
            let mut value_with_bad_field = valid.clone();
            value_with_bad_field[field] = value;
            let error = request.receipt(value_with_bad_field).unwrap_err();
            assert_eq!(error.code, "outcome_unknown");
            assert!(!error.message.contains(CANARY));
        }
        let mut remove = mutation();
        remove["operation"] = json!("remove");
        remove["secret"] = Value::Null;
        let request = policy.mutation(&ctx, remove).unwrap();
        let mut valid_remove = receipt(request.request_id());
        valid_remove["operation"] = json!("remove");
        assert!(request.receipt(valid_remove.clone()).is_err());
        valid_remove["configured"] = json!(false);
        assert_eq!(request.receipt(valid_remove.clone()).unwrap(), valid_remove);
    }

    #[test]
    fn lookup_rejects_uncanonical_ids_foreign_receipts_and_unlisted_operations() {
        let ctx = context();
        let mut only_replace = grant();
        only_replace["descriptor"]["operations"] = json!(["replace"]);
        let descriptor: Descriptor = serde_json::from_value(only_replace["descriptor"].clone()).unwrap();
        let digest = descriptor.hash().unwrap();
        let policy = parse(vec![only_replace], &profile()).unwrap();
        for id in [
            "12345678-9abc-5def-8123-456789abcdef",
            "12345678-9abc-4def-7123-456789abcdef",
            "12345678-9abc-4def-8123-456789abcdeF",
            "123456789abc4def8123456789abcdef",
        ] {
            assert!(policy.lookup(&ctx, lookup(id)).is_err());
        }
        let request = policy.lookup(&ctx, lookup(EXAMPLE_ID)).unwrap();
        let mut valid = receipt(EXAMPLE_ID);
        valid["capability_sha256"] = json!(digest);
        let found = json!({"status":"found","receipt":valid});
        let missing = json!({"status":"not_recorded","receipt":null});
        assert_eq!(request.receipt(found.clone()).unwrap(), found);
        assert_eq!(request.receipt(missing.clone()).unwrap(), missing);
        let mut foreign = valid.clone();
        foreign["request_id"] = json!("12345678-9abc-4def-a123-456789abcdef");
        let mut unlisted = valid;
        unlisted["operation"] = json!("remove");
        unlisted["configured"] = json!(false);
        for invalid in [
            json!({"status":"not_recorded"}),
            json!({"status":"not_recorded","receipt":unlisted}),
            json!({"status":"found","receipt":null}),
            json!({"status":"found","receipt":foreign}),
            json!({"status":"found","receipt":unlisted}),
            json!({"status":"not_recorded","receipt":null,"secret":CANARY}),
        ] {
            let error = request.receipt(invalid).unwrap_err();
            assert_eq!(error.code, "outcome_unknown");
            assert!(!error.message.contains(CANARY));
        }
    }

    #[test]
    fn unknown_failure_strings_and_known_error_details_are_sanitized() {
        for code in [
            CANARY,
            "bad_request",
            "stale_revision",
            "request_id_conflict",
            "unsupported",
            "disconnected",
        ] {
            for attempted in [false, true] {
                let error = safe_error(UiError::new(code, CANARY), attempted);
                assert!(!error.message.contains(CANARY));
                assert!(!error.code.contains(CANARY));
            }
        }
    }
}

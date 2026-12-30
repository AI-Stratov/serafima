use std::collections::{BTreeMap, BTreeSet};

use base64::Engine;
use serde::{Deserialize, Serialize};

use super::draft_policy::{Binding, Policy, digest, is_hash, sha256, strict_json};
use super::drafts::{DraftEntry, DraftKey};

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Legacy {
    pub version: u32,
    pub drafts: BTreeMap<String, DraftEntry>,
}

#[cfg(test)]
#[path = "draft_transition_tests.rs"]
mod tests;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct State {
    pub version: u32,
    pub binding: Binding,
    pub revision: u64,
    pub drafts: BTreeMap<String, DraftEntry>,
    #[serde(deserialize_with = "unique_set")]
    pub cleared: BTreeSet<String>,
    pub migration: Option<Migration>,
    pub recovery: BTreeMap<String, RecoveryRecord>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Family {
    pub owner_group: String,
    pub context_contract: String,
    pub scope_key: String,
}

impl Family {
    pub fn of(key: &DraftKey) -> Self {
        Self {
            owner_group: key.owner.clone(),
            context_contract: key.context_contract.clone(),
            scope_key: key.scope_key.clone(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    pub key: String,
    pub entry_sha256: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Copied,
    Duplicate,
    KeptCurrent,
    Blocked,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    ConflictArchive,
    AmbiguousTarget,
    UnknownIssuer,
    UnmappedSource,
    InvalidLegacyKey,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Receipt {
    pub target_key: Option<String>,
    pub family: Option<Family>,
    pub sources: Vec<Source>,
    pub outcome: Outcome,
    pub reason: Option<Reason>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Migration {
    pub id: String,
    pub policy_json: String,
    pub policy_sha256: String,
    pub source_base64: String,
    pub source_sha256: String,
    pub source_mode: u32,
    pub receipts: BTreeMap<String, Receipt>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Choice {
    Source,
    Current,
    Empty,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecoveryInput {
    pub request_id: String,
    pub expected_store_sha256: String,
    pub expected_policy_sha256: String,
    pub receipt_id: String,
    pub choice: Choice,
    pub source_sha256: Option<String>,
    pub expected_target_sha256: Option<String>,
    pub acknowledge_unknown_issuer: bool,
}

impl RecoveryInput {
    fn validate(&self) -> Result<(), String> {
        if self.request_id.is_empty()
            || self.request_id.len() > 128
            || self.request_id.chars().any(char::is_control)
            || !is_hash(&self.expected_store_sha256)
            || !is_hash(&self.expected_policy_sha256)
            || !is_hash(&self.receipt_id)
            || self.source_sha256.as_ref().is_some_and(|digest| !is_hash(digest))
            || self
                .expected_target_sha256
                .as_ref()
                .is_some_and(|digest| !is_hash(digest))
        {
            return Err("Некорректное решение о восстановлении".into());
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecoveryReceipt {
    pub request_id: String,
    pub migration_id: String,
    pub receipt_id: String,
    pub choice: Choice,
    pub source_sha256: Option<String>,
    pub target_key: Option<String>,
    pub before_revision: u64,
    pub resource_revision: u64,
    pub changed: bool,
    pub authority: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecoveryRecord {
    pub request_sha256: String,
    pub request: RecoveryInput,
    pub policy_json: String,
    pub policy_sha256: String,
    pub receipt: RecoveryReceipt,
}

fn unique_set<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<BTreeSet<String>, D::Error> {
    let values = Vec::<String>::deserialize(deserializer)?;
    let unique = values.iter().cloned().collect::<BTreeSet<_>>();
    if unique.len() != values.len() {
        return Err(serde::de::Error::custom("duplicate cleared key"));
    }
    Ok(unique)
}

impl Migration {
    pub fn original(&self) -> Result<Legacy, String> {
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(&self.source_base64)
            .map_err(|_| "Повреждён архив черновиков")?;
        if sha256(&bytes) != self.source_sha256
            || self.id != self.source_sha256
            || sha256(self.policy_json.as_bytes()) != self.policy_sha256
        {
            return Err("Повреждены свидетельства перехода черновиков".into());
        }
        let legacy: Legacy = serde_json::from_value(strict_json(&bytes)?).map_err(|_| "Повреждён архив черновиков")?;
        if legacy.version != 1 {
            return Err("Версия архива черновиков не поддерживается".into());
        }
        Ok(legacy)
    }

    fn receipt_id(&self, receipt: &Receipt) -> Result<String, String> {
        digest(&(
            &self.id,
            &self.policy_sha256,
            &receipt.target_key,
            &receipt.family,
            &receipt.sources,
        ))
    }

    pub fn selected(&self, receipt_id: &str, source_sha256: &str) -> Result<DraftEntry, String> {
        let receipt = self
            .receipts
            .get(receipt_id)
            .ok_or("Свидетельство восстановления не найдено")?;
        let original = self.original()?;
        let mut selected = None;
        for source in receipt
            .sources
            .iter()
            .filter(|source| source.entry_sha256 == source_sha256)
        {
            let entry = original
                .drafts
                .get(&source.key)
                .ok_or("Источник восстановления не найден")?;
            if digest(entry)? != source.entry_sha256 {
                return Err("Изменён источник восстановления".into());
            }
            if selected.as_ref().is_some_and(|previous: &DraftEntry| previous != entry) {
                return Err("Неоднозначный источник восстановления".into());
            }
            selected = Some(entry.clone());
        }
        selected.ok_or("Источник восстановления не найден".into())
    }
}

impl State {
    pub fn empty(binding: Binding) -> Self {
        Self {
            version: 2,
            binding,
            revision: 0,
            drafts: BTreeMap::new(),
            cleared: BTreeSet::new(),
            migration: None,
            recovery: BTreeMap::new(),
        }
    }

    pub fn transition(
        raw: &[u8],
        source_mode: u32,
        binding: Binding,
        policy_json: &str,
        policy: &Policy,
    ) -> Result<Self, String> {
        let state = Self::build_transition(raw, source_mode, binding, policy_json, policy)?;
        state.validate()?;
        Ok(state)
    }

    fn build_transition(
        raw: &[u8],
        source_mode: u32,
        binding: Binding,
        policy_json: &str,
        policy: &Policy,
    ) -> Result<Self, String> {
        let legacy: Legacy = serde_json::from_value(strict_json(raw)?).map_err(|_| "Файл черновиков повреждён")?;
        if legacy.version != 1 {
            return Err("Версия черновиков не поддерживается".into());
        }
        let mut state = Self::empty(binding);
        let mut migration = Migration {
            id: sha256(raw),
            policy_json: policy_json.to_string(),
            policy_sha256: sha256(policy_json.as_bytes()),
            source_base64: base64::engine::general_purpose::STANDARD.encode(raw),
            source_sha256: sha256(raw),
            source_mode,
            receipts: BTreeMap::new(),
        };
        for (key, entry) in &legacy.drafts {
            if DraftKey::parse(key).is_some_and(|key| key.surface != "surface:") {
                state.drafts.insert(key.clone(), entry.clone());
            }
        }
        let mut groups: BTreeMap<String, Vec<Source>> = BTreeMap::new();
        for (source, entry) in &legacy.drafts {
            let Some(key) = DraftKey::parse(source) else {
                let receipt = Receipt {
                    target_key: None,
                    family: None,
                    sources: vec![Source {
                        key: source.clone(),
                        entry_sha256: digest(entry)?,
                    }],
                    outcome: Outcome::Blocked,
                    reason: Some(Reason::InvalidLegacyKey),
                };
                migration.receipts.insert(migration.receipt_id(&receipt)?, receipt);
                continue;
            };
            if key.surface != "surface:" {
                continue;
            }
            let targets = policy
                .rules
                .iter()
                .filter(|rule| rule.matches(&key))
                .map(|rule| rule.target(&key).canonical())
                .collect::<BTreeSet<_>>();
            if targets.len() == 1 {
                groups
                    .entry(targets.into_iter().next().unwrap())
                    .or_default()
                    .push(Source {
                        key: source.clone(),
                        entry_sha256: digest(entry)?,
                    });
            } else {
                let receipt = Receipt {
                    target_key: None,
                    family: Some(Family::of(&key)),
                    sources: vec![Source {
                        key: source.clone(),
                        entry_sha256: digest(entry)?,
                    }],
                    outcome: Outcome::Blocked,
                    reason: Some(if targets.is_empty() {
                        Reason::UnmappedSource
                    } else {
                        Reason::AmbiguousTarget
                    }),
                };
                migration.receipts.insert(migration.receipt_id(&receipt)?, receipt);
            }
        }
        for (target, sources) in groups {
            let selected = legacy.drafts.get(&sources[0].key).unwrap();
            let different = sources
                .iter()
                .any(|source| legacy.drafts.get(&source.key) != Some(selected));
            let (outcome, reason) = if let Some(current) = state.drafts.get(&target) {
                if current == selected && !different {
                    (Outcome::Duplicate, None)
                } else {
                    (Outcome::KeptCurrent, Some(Reason::ConflictArchive))
                }
            } else if different {
                (Outcome::Blocked, Some(Reason::AmbiguousTarget))
            } else {
                state.drafts.insert(target.clone(), selected.clone());
                (Outcome::Copied, None)
            };
            let receipt = Receipt {
                family: DraftKey::parse(&target).map(|key| Family::of(&key)),
                target_key: Some(target),
                sources,
                outcome,
                reason,
            };
            migration.receipts.insert(migration.receipt_id(&receipt)?, receipt);
        }
        let mut cross: BTreeMap<String, BTreeMap<String, Source>> = BTreeMap::new();
        for (source, entry) in &legacy.drafts {
            let Some(key) = DraftKey::parse(source) else {
                continue;
            };
            for rule in policy.cross_context.iter().filter(|rule| rule.matches(&key)) {
                cross.entry(rule.target(&key).canonical()).or_default().insert(
                    source.clone(),
                    Source {
                        key: source.clone(),
                        entry_sha256: digest(entry)?,
                    },
                );
            }
        }
        for (target, sources) in cross {
            let sources = sources.into_values().collect::<Vec<_>>();
            let different = sources
                .iter()
                .map(|source| &source.entry_sha256)
                .collect::<BTreeSet<_>>()
                .len()
                > 1;
            let outcome = if state.drafts.contains_key(&target) {
                Outcome::KeptCurrent
            } else {
                Outcome::Blocked
            };
            let receipt = Receipt {
                family: DraftKey::parse(&target).map(|key| Family::of(&key)),
                target_key: Some(target),
                sources,
                outcome,
                reason: Some(if different {
                    Reason::AmbiguousTarget
                } else {
                    Reason::UnknownIssuer
                }),
            };
            migration.receipts.insert(migration.receipt_id(&receipt)?, receipt);
        }
        state.revision = 1;
        state.migration = Some(migration);
        Ok(state)
    }

    pub fn resolved(&self, receipt_id: &str) -> bool {
        self.recovery
            .values()
            .any(|record| record.receipt.receipt_id == receipt_id)
    }

    pub fn blocked(&self, key: &DraftKey) -> bool {
        let canonical = key.canonical();
        if self.drafts.contains_key(&canonical) || self.cleared.contains(&canonical) {
            return false;
        }
        self.migration.as_ref().is_some_and(|migration| {
            migration.receipts.iter().any(|(id, receipt)| {
                receipt.outcome == Outcome::Blocked
                    && !self.resolved(id)
                    && (receipt.target_key.as_ref() == Some(&canonical)
                        || (receipt.target_key.is_none() && receipt.family.as_ref() == Some(&Family::of(key))))
            })
        })
    }

    pub fn validate(&self) -> Result<(), String> {
        if self.version != 2 {
            return Err("Версия черновиков не поддерживается".into());
        }
        self.binding.validate()?;
        if self
            .drafts
            .keys()
            .chain(self.cleared.iter())
            .any(|key| DraftKey::parse(key).is_none_or(|key| key.surface == "surface:"))
            || self.cleared.iter().any(|key| self.drafts.contains_key(key))
        {
            return Err("Некорректная область сохранённых черновиков".into());
        }
        let Some(migration) = &self.migration else {
            if !self.recovery.is_empty() {
                return Err("Восстановление без свидетельства перехода".into());
            }
            return Ok(());
        };
        let original = migration.original()?;
        if self.revision == 0 || migration.source_mode > 0o7777 {
            return Err("Некорректная ревизия или metadata перехода".into());
        }
        let policy: Policy = serde_json::from_value(strict_json(migration.policy_json.as_bytes())?)
            .map_err(|_| "Повреждены правила перехода")?;
        policy.validate()?;
        let raw = base64::engine::general_purpose::STANDARD
            .decode(&migration.source_base64)
            .map_err(|_| "Повреждён архив черновиков")?;
        let expected = Self::build_transition(
            &raw,
            migration.source_mode,
            self.binding.clone(),
            &migration.policy_json,
            &policy,
        )?;
        if digest(&expected.migration.as_ref().unwrap().receipts)? != digest(&migration.receipts)? {
            return Err("Изменены свидетельства перехода черновиков".into());
        }
        for (id, receipt) in &migration.receipts {
            if !is_hash(id)
                || *id != migration.receipt_id(receipt)?
                || receipt.sources.is_empty()
                || receipt
                    .target_key
                    .as_ref()
                    .is_some_and(|target| DraftKey::parse(target).is_none_or(|key| key.surface == "surface:"))
                || receipt.sources.windows(2).any(|pair| pair[0].key >= pair[1].key)
            {
                return Err("Повреждено свидетельство перехода".into());
            }
            for source in &receipt.sources {
                if original.drafts.get(&source.key).map(digest).transpose()?.as_ref() != Some(&source.entry_sha256) {
                    return Err("Изменён источник черновика".into());
                }
            }
        }
        let mut revisions = BTreeSet::new();
        for (id, record) in &self.recovery {
            record.request.validate()?;
            if id != &record.request.request_id
                || digest(&record.request)? != record.request_sha256
                || sha256(record.policy_json.as_bytes()) != record.policy_sha256
                || record.policy_sha256 != record.request.expected_policy_sha256
                || record.receipt.request_id != *id
                || record.receipt.receipt_id != record.request.receipt_id
                || record.receipt.choice != record.request.choice
                || record.receipt.source_sha256 != record.request.source_sha256
                || record.receipt.migration_id != migration.id
                || !migration.receipts.contains_key(&record.receipt.receipt_id)
                || record.receipt.authority != "owner_recovery"
                || record.receipt.resource_revision
                    != record
                        .receipt
                        .before_revision
                        .checked_add(1)
                        .ok_or("Исчерпана ревизия черновиков")?
                || record.receipt.resource_revision > self.revision
                || !record.receipt.changed
            {
                return Err("Повреждён исход восстановления".into());
            }
            if !revisions.insert(record.receipt.resource_revision) {
                return Err("Повторная ревизия восстановления".into());
            }
            let policy: Policy = serde_json::from_value(strict_json(record.policy_json.as_bytes())?)
                .map_err(|_| "Повреждены правила восстановления")?;
            policy.validate()?;
            let source_receipt = &migration.receipts[&record.receipt.receipt_id];
            if self.recovery_target(source_receipt, &policy)? != record.receipt.target_key
                || !is_hash(&record.request.expected_store_sha256)
            {
                return Err("Изменена область восстановления".into());
            }
            match record.request.choice {
                Choice::Source => {
                    let target = record
                        .receipt
                        .target_key
                        .as_deref()
                        .and_then(DraftKey::parse)
                        .ok_or("Нет области восстановления")?;
                    migration.selected(
                        &record.request.receipt_id,
                        record
                            .request
                            .source_sha256
                            .as_deref()
                            .ok_or("Нет источника восстановления")?,
                    )?;
                    if source_receipt
                        .sources
                        .iter()
                        .filter_map(|source| DraftKey::parse(&source.key))
                        .any(|source| source.context_contract != target.context_contract)
                        && !record.request.acknowledge_unknown_issuer
                    {
                        return Err("Нет решения об источнике восстановления".into());
                    }
                }
                Choice::Current | Choice::Empty => {
                    if record.request.source_sha256.is_some() {
                        return Err("Неожиданный источник восстановления".into());
                    }
                }
            }
        }
        Ok(())
    }

    pub fn recovery_target(&self, receipt: &Receipt, policy: &Policy) -> Result<Option<String>, String> {
        let mut targets = BTreeSet::new();
        for source in &receipt.sources {
            if let Some(key) = DraftKey::parse(&source.key) {
                targets.extend(
                    policy
                        .rules
                        .iter()
                        .filter(|rule| rule.matches(&key))
                        .map(|rule| rule.target(&key).canonical()),
                );
                targets.extend(
                    policy
                        .cross_context
                        .iter()
                        .filter(|rule| rule.matches(&key))
                        .map(|rule| rule.target(&key).canonical()),
                );
            }
        }
        if let Some(target) = &receipt.target_key {
            return Ok(targets.contains(target).then(|| target.clone()));
        }
        if targets.len() > 1 {
            return Err("Неоднозначная область восстановления".into());
        }
        Ok(targets.into_iter().next())
    }

    #[cfg(test)]
    pub fn recover(
        &self,
        input: &RecoveryInput,
        store_sha256: &str,
        policy_json: &str,
        policy: &Policy,
    ) -> Result<(Self, RecoveryReceipt), String> {
        input.validate()?;
        let request_sha256 = digest(input)?;
        if let Some(record) = self.recovery.get(&input.request_id) {
            if record.request_sha256 != request_sha256 {
                return Err("request_id_conflict".into());
            }
            return Ok((self.clone(), record.receipt.clone()));
        }
        if input.expected_store_sha256 != store_sha256 || input.expected_policy_sha256 != sha256(policy_json.as_bytes())
        {
            return Err("stale_revision".into());
        }
        let migration = self.migration.as_ref().ok_or("Нет черновиков для восстановления")?;
        let receipt = migration
            .receipts
            .get(&input.receipt_id)
            .ok_or("Свидетельство восстановления не найдено")?;
        let target = self.recovery_target(receipt, policy)?;
        let current = target.as_ref().and_then(|target| self.drafts.get(target));
        if current.map(digest).transpose()? != input.expected_target_sha256 {
            return Err("stale_revision".into());
        }
        let selected = match input.choice {
            Choice::Source => {
                let target = target.as_ref().ok_or("Нет подтверждённой области для восстановления")?;
                let destination = DraftKey::parse(target).ok_or("Некорректная область восстановления")?;
                let cross_context = receipt
                    .sources
                    .iter()
                    .filter_map(|source| DraftKey::parse(&source.key))
                    .any(|source| source.context_contract != destination.context_contract);
                if cross_context && !input.acknowledge_unknown_issuer {
                    return Err("Требуется явное решение об источнике черновика".into());
                }
                Some(migration.selected(
                    &input.receipt_id,
                    input.source_sha256.as_deref().ok_or("Не выбран источник черновика")?,
                )?)
            }
            Choice::Current => {
                if input.source_sha256.is_some() {
                    return Err("Неожиданный источник восстановления".into());
                }
                Some(current.ok_or("Текущий черновик отсутствует")?.clone())
            }
            Choice::Empty => {
                if input.source_sha256.is_some() {
                    return Err("Неожиданный источник восстановления".into());
                }
                None
            }
        };
        let mut candidate = self.clone();
        if let Some(target) = &target {
            if let Some(selected) = selected {
                candidate.drafts.insert(target.clone(), selected);
                candidate.cleared.remove(target);
            } else {
                candidate.drafts.remove(target);
                candidate.cleared.insert(target.clone());
            }
        }
        candidate.revision = self.revision.checked_add(1).ok_or("Исчерпана ревизия черновиков")?;
        let result = RecoveryReceipt {
            request_id: input.request_id.clone(),
            migration_id: migration.id.clone(),
            receipt_id: input.receipt_id.clone(),
            choice: input.choice.clone(),
            source_sha256: input.source_sha256.clone(),
            target_key: target,
            before_revision: self.revision,
            resource_revision: candidate.revision,
            changed: true,
            authority: "owner_recovery".into(),
        };
        candidate.recovery.insert(
            input.request_id.clone(),
            RecoveryRecord {
                request_sha256,
                request: input.clone(),
                policy_json: policy_json.to_string(),
                policy_sha256: sha256(policy_json.as_bytes()),
                receipt: result.clone(),
            },
        );
        candidate.validate()?;
        Ok((candidate, result))
    }
}

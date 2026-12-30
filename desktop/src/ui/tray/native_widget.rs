//! A bounded projection of the tray feed for the macOS widget timeline.

mod appearance;
pub(super) use appearance::publish_appearance;

use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use serde_json::Value;

const SNAPSHOT_VERSION: u8 = 1;
const VISIBLE_CARDS: usize = 3;
const MAX_TITLE_CHARS: usize = 80;
const MAX_SUMMARY_CHARS: usize = 110;
const MAX_SOURCE_CHARS: usize = 64;
const HEARTBEAT_MS: u64 = 10 * 60 * 1_000;
const INBOX_URL: &str = "serafima-tray://inbox";

pub(super) fn opens_inbox(url: &tauri::Url) -> bool {
    url.as_str() == INBOX_URL
}

#[derive(Serialize, PartialEq, Eq)]
struct Card {
    title: String,
    source: String,
    urgent: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    summary: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    created_at: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    starts_at: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    group: Option<CardGroup>,
}

#[derive(Serialize, PartialEq, Eq)]
struct CardGroup {
    reason: String,
    count: usize,
}

fn compact_text(text: &str, limit: usize) -> String {
    text.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .filter(|c| !c.is_control())
        .take(limit)
        .collect()
}

fn card_text<'a>(row: &'a Value, source: &str) -> (&'a str, &'a str) {
    let title = row["title"].as_str().unwrap_or_default().trim();
    let reason = row["why_now"].as_str().unwrap_or_default().trim();
    if source == "telegram"
        && !reason.is_empty()
        && let Some((_, subject)) = title.strip_prefix("Telegram [").and_then(|text| text.split_once("]: "))
    {
        return (reason, subject);
    }
    let mut compact = title;
    if source == "gitlab"
        && let Some(project) = row["project_key"].as_str()
        && let Some(rest) = title.strip_prefix(project).and_then(|text| text.strip_prefix(' '))
        && rest.starts_with('!')
    {
        compact = rest;
    }
    if let Some((id, rest)) = compact.split_once(|c: char| c == ':' || c.is_whitespace()) {
        let ticket = id
            .split_once('-')
            .filter(|(key, _)| !key.is_empty() && key.chars().all(|ch| matches!(ch, 'A'..='Z' | 'А'..='Я' | 'Ё')))
            .map(|(_, digits)| digits);
        let digits = id.strip_prefix(['!', '#']).or(ticket);
        if digits.is_some_and(|digits| !digits.is_empty() && digits.bytes().all(|c| c.is_ascii_digit()))
            && !rest.trim().is_empty()
        {
            return (rest.trim_start(), reason);
        }
    }
    (title, reason)
}

fn timestamp(text: &str) -> Option<&str> {
    (text.len() <= 35
        && text.as_bytes().get(10) == Some(&b'T')
        && text.bytes().all(|c| c.is_ascii_digit() || b"-T:+.Z".contains(&c)))
    .then_some(text)
}

fn calendar_start<'a>(row: &'a Value, source: &str, reason: &'a str) -> Option<&'a str> {
    if !matches!(source, "calendar" | "caldav") {
        return None;
    }
    timestamp(reason).or_else(|| {
        let event = row["dedupe_key"].as_str()?.strip_prefix("calendar:")?;
        event
            .match_indices(':')
            .rev()
            .find_map(|(at, _)| timestamp(&event[at + 1..]))
    })
}

#[derive(Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum Status {
    Ready,
    Offline,
}

#[derive(Deserialize, Serialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum Presence {
    Idle,
    Attention,
    Working,
    Degraded,
}

#[derive(Serialize, PartialEq, Eq)]
pub(super) struct Content {
    status: Status,
    #[serde(skip_serializing_if = "Option::is_none")]
    presence: Option<Presence>,
    total_open: u64,
    cards: Vec<Card>,
}

impl Content {
    pub(super) fn from_feed(feed: &Value) -> Option<Self> {
        let total_open = feed["total_open"].as_u64()?;
        let mut groups: Vec<(&str, Card)> = Vec::with_capacity(VISIBLE_CARDS);
        for row in feed["cards"].as_array()? {
            let source = row["source_kind"]
                .as_str()
                .filter(|s| {
                    s.len() <= MAX_SOURCE_CHARS && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
                })
                .unwrap_or_default();
            let (title, reason) = card_text(row, source);
            let title = compact_text(title, MAX_TITLE_CHARS);
            if title.is_empty() {
                continue;
            }
            let key = reason.to_lowercase();
            if !source.is_empty()
                && !key.is_empty()
                && let Some((first_reason, first)) = groups
                    .iter_mut()
                    .find(|(label, first)| first.source == source && label.to_lowercase() == key)
            {
                let group = first.group.get_or_insert_with(|| CardGroup {
                    reason: compact_text(first_reason, MAX_TITLE_CHARS),
                    count: 1,
                });
                group.count += 1;
                continue;
            }
            if groups.len() == VISIBLE_CARDS {
                continue;
            }
            let summary = row["summary"]
                .as_str()
                .filter(|text| groups.is_empty() && !text.trim().is_empty())
                .map(|text| compact_text(text, MAX_SUMMARY_CHARS));
            let card = Card {
                title,
                source: source.to_owned(),
                urgent: row["urgency"] == "urgent",
                summary,
                created_at: row["created_at"].as_str().and_then(timestamp).map(str::to_owned),
                starts_at: calendar_start(row, source, reason).map(str::to_owned),
                group: None,
            };
            groups.push((reason, card));
        }
        Some(Self {
            status: Status::Ready,
            presence: serde_json::from_value(feed["presence_state"].clone()).ok(),
            total_open,
            cards: groups.into_iter().map(|(_, card)| card).collect(),
        })
    }

    pub(super) fn offline() -> Self {
        Self {
            status: Status::Offline,
            presence: None,
            total_open: 0,
            cards: Vec::new(),
        }
    }
}

#[derive(Serialize)]
struct Snapshot<'a> {
    version: u8,
    updated_at_ms: u64,
    #[serde(flatten)]
    content: &'a Content,
}

#[derive(Default)]
pub(super) struct Publisher {
    last: Mutex<Option<(Content, u64)>>,
}

impl Publisher {
    pub(super) fn publish(&self, content: Content) -> bool {
        self.update(content, super::now_millis(), |data, reload| unsafe {
            serafima_widget_publish(data.as_ptr(), data.len(), u8::from(reload)) == 0
        })
    }

    fn update(&self, content: Content, updated_at_ms: u64, write: impl FnOnce(&[u8], bool) -> bool) -> bool {
        let mut last = self.last.lock().unwrap();
        let mut reload = true;
        if let Some((previous, timestamp)) = &*last
            && previous == &content
        {
            let elapsed = updated_at_ms.checked_sub(*timestamp);
            if content.status == Status::Offline || elapsed.is_some_and(|gap| gap < HEARTBEAT_MS) {
                return true;
            }
            reload = elapsed.is_none_or(|gap| gap >= 2 * HEARTBEAT_MS);
        }
        let data = serde_json::to_vec(&Snapshot {
            version: SNAPSHOT_VERSION,
            updated_at_ms,
            content: &content,
        })
        .expect("widget snapshot contains only text, numbers and booleans");
        if !write(&data, reload) {
            return false;
        }
        *last = Some((content, updated_at_ms));
        true
    }
}

unsafe extern "C" {
    fn serafima_widget_publish(bytes: *const u8, count: usize, reload: u8) -> i32;
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn publishes_only_display_fields_in_feed_order_and_bounded_size() {
        let feed = json!({"total_open":9, "active_tasks":["private"], "cards":[
            {"title":" Первое ", "source_kind":"jira","urgency":"urgent","summary":"      К сроку\n  нужен ответ","actions":[{"url":"https://example.invalid"}]},
            {"title":"  "}, {"title":"Второе", "source_kind":"external/feed","summary":"unused body"},
            {"title":"а".repeat(120),"source_kind":"my_plugin"}, {"title":"Четвертое"}
        ]});
        let mut deliveries = Vec::new();
        let publisher = Publisher::default();
        assert!(
            publisher.update(Content::from_feed(&feed).unwrap(), 12, |bytes, reload| {
                assert!(reload);
                deliveries.push(serde_json::from_slice::<Value>(bytes).unwrap());
                true
            })
        );
        assert_eq!(
            deliveries[0],
            json!({"version":1,"updated_at_ms":12,"status":"ready","total_open":9,"cards":[
                {"title":"Первое","source":"jira","urgent":true,"summary":"К сроку нужен ответ"},
                {"title":"Второе","source":"","urgent":false},
                {"title":"а".repeat(MAX_TITLE_CHARS),"source":"my_plugin","urgent":false}
            ]})
        );
        assert!(Content::from_feed(&json!({"cards":[]})).is_none());
    }

    #[test]
    fn groups_visible_rows_in_feed_order_and_only_shares_displayed_metadata() {
        let start = "2026-11-30T11:30:00Z";
        let published = "2026-11-30T11:18:00.123456+00:00";
        let feed = json!({"total_open":7,"presence_state":"degraded","cards":[
            {"source_kind":"jira","title":"Лимиты","summary":"я".repeat(150),"why_now":"без движения","created_at":published},
            {"source_kind":"calendar","title":"Синк","dedupe_key":format!("calendar:private:{start}"),"why_now":"Начало в 11:30 UTC"},
            {"source_kind":"caldav","title":"Обзор","why_now":start},
            {"source_kind":"jira","title":"Четвёртая","why_now":"другая причина"},
            {"source_kind":"jira","title":"Токены","why_now":" Без движения ","summary":"private"}
        ]});
        let value = serde_json::to_value(Content::from_feed(&feed).unwrap()).unwrap();
        assert_eq!(value["presence"], "degraded");
        let cards = value["cards"].as_array().unwrap();
        assert_eq!(cards.len(), VISIBLE_CARDS);
        assert_eq!(cards[0]["group"], json!({"reason":"без движения","count":2}));
        assert_eq!(cards[0]["summary"], "я".repeat(MAX_SUMMARY_CHARS));
        assert_eq!(cards[0]["created_at"], published);
        assert_eq!(cards[1]["starts_at"], start);
        assert_eq!(cards[2]["starts_at"], start);
        assert!(!value.to_string().contains("private"));
        assert!(timestamp("2026-11-30Tsend-private-content").is_none());
    }

    #[test]
    fn keeps_the_subject_visible_instead_of_a_project_and_reference() {
        let mr = json!({"title":"team/repo !493: Проверить обработчик","project_key":"team/repo"});
        assert_eq!(card_text(&mr, "gitlab").0, "Проверить обработчик");
        assert_eq!(
            card_text(&json!({"title":"ABC-42: Новый лимит"}), "jira").0,
            "Новый лимит"
        );
        assert_eq!(card_text(&json!({"title":"Хочу #1: идею"}), "jira").0, "Хочу #1: идею");
        assert_eq!(
            card_text(
                &json!({"title":"Telegram [Команда]: Вопрос","why_now":"Сверить срок"}),
                "telegram"
            ),
            ("Сверить срок", "Вопрос")
        );
    }

    #[test]
    fn refreshes_unchanged_data_without_spending_a_reload_and_retries_failed_delivery() {
        let publisher = Publisher::default();
        let ready = || Content::from_feed(&json!({"cards":[],"total_open":0})).unwrap();
        let start = 1_000;
        let mut delivered = Vec::new();
        let mut write = |_: &[u8], reload| {
            delivered.push(reload);
            true
        };
        assert!(!publisher.update(ready(), start, |_, _| false));
        assert!(publisher.update(ready(), start, &mut write));
        assert!(publisher.update(ready(), start + 30_000, &mut write));
        assert!(publisher.update(ready(), start + HEARTBEAT_MS, &mut write));
        assert!(publisher.update(ready(), start + 4 * HEARTBEAT_MS, &mut write));
        assert!(publisher.update(Content::offline(), start + 4 * HEARTBEAT_MS, &mut write));
        assert!(publisher.update(Content::offline(), start + 8 * HEARTBEAT_MS, &mut write));
        assert_eq!(delivered, [true, false, true, true]);
    }

    #[test]
    fn widget_click_accepts_only_the_inbox_route() {
        assert!(opens_inbox(&tauri::Url::parse(INBOX_URL).unwrap()));
        for other in [
            "https://inbox",
            "serafima-tray://inbox/settings",
            "serafima-tray://inbox?command=send",
            "serafima-tray://elsewhere",
        ] {
            assert!(!opens_inbox(&tauri::Url::parse(other).unwrap()));
        }
    }
}

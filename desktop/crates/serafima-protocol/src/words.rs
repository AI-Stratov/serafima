macro_rules! words {
    ($($(#[$doc:meta])* $group:ident { $($name:ident $key:literal $word:literal,)+ })+) => {
        $(
            $(#[$doc])*
            pub mod $group {
                $(pub const $name: &str = $word;)+
                pub const ALL: &[(&str, &str)] = &[$(($key, $word)),+];
            }
        )+

        pub const ALL: &[(&str, &[(&str, &str)])] = &[$((stringify!($group), $group::ALL)),+];
    };
}

words! {

    choice {
        APPROVE "approve" "Да",
        DENY "deny" "Нет",
        GONE "gone" "Уже решено",
    }

    decision {
        OWN "own" "Своя",
        KEEP_NEW "keep_new" "Оставить новую",
        KEEP_OLD "keep_old" "Оставить старую",
    }

    button {
        RETRY "retry" "Повторить",
        ASK_AGAIN "ask_again" "Спросить снова",
    }
    goal {
        PROMPT "prompt" "Опиши, что должно получиться",
    }

    level {
        ASK "ask" "спрашивать",
        NOTIFY "notify" "делать и сообщать после",
        ALLOW "allow" "делать молча",
    }

    effect {
        READ "read" "чтение",
        OWN "own" "своё",
        CONFIG "config" "настройка",
        EXTERNAL "external" "наружу",
        IRREVERSIBLE "irreversible" "необратимое",
    }

    kind {
        GOAL "goal" "цель",
        TASK "task" "задача",
        ATTEMPT "attempt" "попытка",
    }

    holder {
        SIMA "sima" "Сима",
        ROLE "role" "роль",
        OWNER "owner" "владелец",
    }

    state {
        OPENED "opened" "заведена",
        WORKING "working" "в работе",
        WAITING "waiting" "ждёт исполнителя",
        DONE "done" "выполнена исполнителем",
        REVIEW "review" "на приёмке",
        ACCEPTED "accepted" "принята",
        RETURNED "returned" "возвращена",
        FAILED "failed" "провалена",
        CANCELLED "cancelled" "отменена",
        IMPOSSIBLE "impossible" "невыполнима",
        WITH_OWNER "with_owner" "у владельца",
    }

    stop {
        BUDGET "budget" "бюджет обращений",
        STALL "stall" "застой",
        OWNER "owner" "решение владельца",
        IMPOSSIBLE "impossible" "невыполнимо",
        MOOT "moot" "цель больше не нужна",
        AWAY "away" "раннер замолчал",
        REJECTED "rejected" "отчёт отклонён",
        GONE "gone" "задание не дошло до исполнителя",
        FORGOTTEN "forgotten" "его больше нет",
    }

    basis {
        REPORT "report" "владелец принял отчёт",
        READS "reads" "по чтениям систем",
        ACCEPTOR "acceptor" "по сверке приёмщика",
        OWNER "owner" "по подтверждению владельца",
        MR "mr" "ветка исполнителя ушла в MR",
    }
    effort {
        LIGHT "light" "лёгкое",
        NORMAL "normal" "обычное",
        DEEP "deep" "глубокое",
    }
    data {
        WORK "work" "рабочее",
        PERSONAL "personal" "личное",
    }

    step {
        PROGRESS "progress" "есть движение",
        STILL "still" "без движения",
    }

    proposal {
        ACCEPT "accept" "принять",
        REJECT "reject" "отклонить",
        RETURN "return" "вернуть",
        NONE "none" "приёмщик не смотрел",
    }

    role {
        TRIAL "trial" "пробная",
        ACTIVE "active" "активная",
        QUIET "quiet" "затихла",
        PINNED "pinned" "закреплена владельцем",
    }

    place {
        SIMA "self" "сама Сима",
        SUBAGENT "subagent" "подагент",
        EXECUTOR "executor" "исполнитель",
    }

    output {
        WORK "work" "в работу через приёмщика",
        FINDINGS "findings" "в находки",
        SUMMARY "summary" "итог через приёмщика, как сказать - решает внимание",
    }

    entry {
        ACTION "action" "действие",
        DECISION "decision" "решение внимания",
        REFUSED "refused" "отказ владельца",
        STEP "step" "смена ступени",
        OFFER "offer" "предложение ступени",
    }

    verdict {
        NOW "now" "сейчас",
        ASK "ask" "вопрос с кнопкой",
        DIGEST "digest" "в сводку",
        SILENT "silent" "промолчала",
        DEFERRED "deferred" "отложено",
        REPEAT "repeat" "повтор",
        MOVED "moved" "сдвинула работу",
        OPENED "opened" "завела работу",
    }

    reason {
        UNIMPORTANT "unimportant" "модель сочла неважным",
        SHADOW "shadow" "тень",
        OFF_HOURS "off_hours" "вне рабочего времени",
        QUIET "quiet" "тишина",
        SLEEP "sleep" "сон владельца",
        MEETING "meeting" "встреча",
        DUPLICATE "duplicate" "дубль",
        NOT_NEW "not_new" "не ново",
        NOT_OWNERS "not_owners" "не про владельца",
        CAN_WAIT "can_wait" "подождёт",
        IN_WORK "in_work" "уже в работе",
        NEEDS_ACTION "needs_action" "нужно действие",
        OCCASION "occasion" "повод роли",
        NO_ROLE "no_role" "повод без роли",
        ASKS "asks" "обращения кончились",
        UNANSWERED "unanswered" "платформа не ответила",
        OWN "own" "сделал сам владелец",
    }

    cause {
        STEP "step" "такое ты ещё не разрешал без спроса",
        RULE "rule" "в одном ходе чужой текст, действие наружу и настройки",
        REFUSED "refused" "сегодня уже было «Нет»",
        IRREVERSIBLE "irreversible" "необратимое",
        OWNER_ONLY "owner_only" "решаешь только ты",
        ROBOT "robot" "просьба с робота",
        FOREIGN "foreign" "чужой текст в разговоре",
        ROLE "role" "просила роль",
        RAISE "raise" "предложение доверять больше",
        BRAKE "brake" "работа остановилась",
        AGAIN "again" "повтор после «Нет»",
        GOAL "goal" "вопрос по цели",
    }

    pause {
        OWNER "owner" "владелец словом",
        CABINET "cabinet" "владелец в кабинете",
        REFUSALS "refusals" "Сима после отказов подряд",
    }

    mark {
        UNSURE "unsure" "не уверена",
        UNVERIFIED "unverified" "не проверено",
        PROPOSAL "proposal" "предлагаю",
    }

    heard {
        APP "app" "голосом",
        TELEGRAM "telegram" "голосом в Telegram",
        BODY "body" "голосом с робота",
    }

    unheard {
        OFF "off" "Распознавание речи не настроено.",
        SILENCE "silence" "Не расслышала.",
        FORMAT "format" "Не разобрала запись: такой звук я не читаю.",
        AWAY "away" "Не расслышала: распознавание сейчас не отвечает.",
    }

    access {
        WRITE "write" "чтение и запись",
        READ "read" "только чтение",
    }

    limit {
        INTERRUPTIONS "interruptions" "норма обращений в день",
        PARALLEL "parallel" "работ на платформе разом",
        NIGHT_REQUESTS "night_requests" "запросов к платформе за ночь",
        NIGHT_CANDIDATES "night_candidates" "вариантов промптов за ночь",
        MERGE_REQUESTS "merge_requests" "своих открытых MR в GitLab",
        COPY_DAYS "copy_days" "дней копия с правкой ждёт решения до напоминания и ещё столько же до уборки",
    }

    executor {
        ANY "any" "любые работы",
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn one_key_one_word_and_only_hyphens() {
        let mut groups = std::collections::HashSet::new();
        for (group, table) in ALL {
            assert!(groups.insert(*group), "группа {group} дважды");
            let mut keys = std::collections::HashSet::new();
            let mut words = std::collections::HashSet::new();
            for (key, word) in *table {
                assert!(keys.insert(*key), "{group}.{key}: у ключа две подписи");
                assert!(words.insert(*word), "{group}: «{word}» у двух ключей");
                assert!(
                    !word.contains(['\u{2014}', '\u{2013}']),
                    "{group}.{key}: только дефисы - «{word}»"
                );
                assert_eq!(word.trim(), *word, "{group}.{key}: пробел по краю");
                assert!(!word.is_empty(), "{group}.{key}: пусто");
            }
        }
    }
}

# Архитектура Серафимы

## Слои и инварианты зависимостей

1. **Платформа (`platform/sdk`, `platform/host`)**
   - `serafima-plugin-api`: базовые типы контрактов, `ConfigError`, `ServiceError`, `PluginEnv`, канонический JSON.
   - `serafima-plugin-sdk`: утилиты для плагинов - Action Gate (`contracts/action_gate.py`, `action_gate.py`), контракты и клиенты памяти (`contracts/memory.py`, `clients/memory.py`), защищённое хранилище подключений (`connection_store.py`, `credential_v2.py`), SQLite WAL helper (`sqlite_store.py`), HTTP-пул, провайдер инструментов и навыки.
   - `platform/host`: исполняет профиль композиции, проверяет контракты и `failure_areas`, изолирует падения внешних интеграций и overlay-плагинов от ядра `core`.
   - Инвариант: `platform/` и `plugins/client-gateway` никогда не импортируют конкретные интеграции (`integration-gitlab`, `integration-jira`, `integration-confluence`, `bridge-stackchan`).

2. **Плагины (`plugins/`)**
   - Память и контекст: `memory-ledger` (append-only журнал SQLite WAL с санитизацией секретов и защитой от петли обратной связи), `memory-engine-fts` (индекс FTS5 + сущности + правила с replay), `company-context` (резолв markdown-знаний и правил владельца), `procedures` (навыки/процедуры).
   - Проактивность и диалог: `suggestions` (лента карточек, порог тишины, журнал фидбека), `agent-basic` (цикл модели и read-only инструментов), `assistant` (ведение диалогов и контекста), `tools-router`, `ui-catalog`, `client-gateway` (WSS API для трея и клиентов), `model-glm`.
   - Интеграции и мост: `integration-gitlab`, `integration-jira`, `integration-confluence` (запись наружу только через Action Gate с серверным `preview_token` и `content_hash`), `bridge-stackchan` (голосовой и WebSocket-мост).
   - Пример: `examples/formatter`.

3. **Продуктовая композиция и overlay (`product/`)**
   - `composition/personal_assistant.py`: собирает профиль `personal_assistant`, изолирует `jira`, `confluence`, `voice_bridge` и все `extra_plugins` в отдельные `failure_areas`, жёстко блокирует замороженные пакеты (`FORBIDDEN_PERSONAL_DISTRIBUTIONS`).
   - `serve_personal_assistant.py`: загружает опциональный `SERAFIMA_OVERLAY_MODULE`, применяет дефолты без перезаписи явных env, безопасно досеивает знания и передаёт `extra_plugins` в профиль.
   - `ops/check-public-hygiene.py`: страж публичной гигиены файлов и истории git.

4. **Клиенты (`desktop/`, `firmware/stackchan/`)**
   - `desktop/`: нативный трей на Tauri/Rust и UI на Vue 3 (поповер, мини-виджет, окно настроек, предпросмотр черновиков Action Gate), использующий локальный крейт `crates/serafima-protocol` для TLS-pinning и ключей связи.
   - `firmware/stackchan/`: прошивка ESP32 (PlatformIO) для настольного компаньона.

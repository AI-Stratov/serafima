# Архитектура Serafima 1.0.0

## Принципы и границы слоёв

1. **Платформа (`platform/host`, `platform/sdk`)**
   - `platform/host`: исполняет профиль композиции, проверяет обязательные (`requires`) и опциональные (`optional_requires`) привязки, изолирует падения внешних интеграций и overlay-плагинов через `failure_areas` и ведёт `TraceStore` (SQLite WAL). В модуле `platform/host/src/backend/infrastructure/runtime/observability.py` реализованы `summarize_metrics`, `export_jsonl` и `export_otlp_json` (утилита `scripts/export-traces.py`). По умолчанию `store_payloads=False`, поэтому промпты и тела запросов в трейсы не попадают.
   - `serafima-plugin-api`: базовые типы контрактов, `ConfigError`, `ServiceError`, `PluginEnv` и канонический JSON.
   - `serafima-plugin-sdk`:
     - `action_gate.py` и `contracts/action_gate.py` - двухфазный Action Gate (`preview_token`, канонический SHA-256 `content_hash`, независимый критик по правилам, атомарный `CommandReceiptStore`, состояние `outcome_unknown` при обрыве после отправки).
     - `bindings.py` - хелпер `has_binding(env, alias)` для единых чистых фабрик плагинов.
     - `citations.py` - сквозная проверка обоснованности ссылок и фактов (`verify_groundedness`, `verify_card_groundedness`).
     - `file_lock.py` и `fs_security.py` - единый кроссплатформенный слой (`fcntl` / `msvcrt`, строгие права `0o700` / `0o600` / `O_NOFOLLOW` / `dir_fd` на Unix и безопасные проверки без POSIX-вызовов на Windows, платформенные каталоги данных и фолбэк обработчиков сигналов).
     - `contracts/memory.py`, `clients/memory.py`, `connection_store.py`, `credential_v2.py`, `sqlite_store.py`, `http_pool.py`, `tools_provider.py`, `skills.py`.
   - **Инверсия зависимостей**: `platform/host`, `platform/sdk` и `plugins/client-gateway` никогда не импортируют конкретные интеграции и не зависят от них в `pyproject.toml`. Инвариант автоматически проверяется тестом `product/tests/test_architecture_invariants.py`.

2. **Плагины (`plugins/`, 20 пакетов)**
   - **Движки агента** (переключаются `SERAFIMA_AGENT_ENGINE=basic|langgraph` за общим контрактом `agent.execute.v1`):
     - `agent-basic` - минимальный цикл без внешних агентных фреймворков.
     - `agent-langgraph` - `StateGraph` на LangGraph с `AsyncSqliteSaver` (`checkpoints.sqlite3`), проверкой бюджетов, паузами HITL (`interrupt` / `Command(resume=...)`), контрактами `agent.checkpoint.run.v1`, `agent.checkpoint.resume.v1` и экспортом графа `agent.graph.mermaid.v1`.
   - **Модель**:
     - `model-openai-compat` - единый адаптер для любого OpenAI-совместимого endpoint (OpenAI, OpenRouter, Ollama, vLLM, GLM): опциональный `credential_env` для локальных серверов без ключа, нормализация URL, SSE и обычный JSON-ответ, а также `/v1/embeddings` через контракт `model.embed.v1`.
   - **Память и контекст**:
     - `memory-ledger` - append-only журнал в SQLite WAL с Ingestion Gate (`sanitize.py`: удаление bidi/control символов, маскирование секретов, защита от петли по `recall_tag`, извлечение сущностей).
     - `memory-engine-fts` - перестраиваемая поисковая проекция (`reset_projection` + `apply_batch`) с режимами `embedding_mode="off"|"local"|"remote"`: SQLite FTS5 (BM25), сущности и 3-канальное RRF-слияние с локальными 256-мерными RU/EN векторами (`MIN_VECTOR_SIMILARITY = 0.25`) или опциональным `optional_requires = {"embedding_model": "model.embed.v1"}`.
     - `company-context` - разрешение markdown-знаний и правил проекта/владельца.
     - `procedures` - переиспользуемые процедуры и навыки.
   - **Диалог, проактивность, инструменты и шлюз**:
     - `assistant` - ведение диалогов, сбор контекста и проверка цитат через `citations.py`.
     - `suggestions` - лента карточек, режим тишины, дедупликация, замена ревизий (`superseding`), журнал обратной связи и проверка groundedness.
     - `tools-router` - маршрутизация инструментов и компактный MCP-адаптер (`mcp_adapter.py`, транспорты `stdio` и HTTP JSON-RPC 2.0) с изоляцией сбоев по контракту доступности (`read_deadline`, `instance_unavailable`).
     - `ui-catalog` - декларативные формы и представления для клиента.
     - `client-gateway` - WSS API для системного трея и внешних клиентов.
   - **7 коннекторов**: `integration-gitlab`, `integration-jira`, `integration-confluence`, `integration-sentry`, `integration-mail-calendar`, `integration-telegram`, `bridge-stackchan`. Запись во внешние системы выполняется только через Action Gate.
   - **Пример**: `examples/formatter`.

3. **Продуктовая композиция и эксплуатация (`product/`, `Dockerfile`, `docker-compose.yml`)**
   - `composition/personal_assistant.py` собирает профиль `personal_assistant`, изолирует внешние коннекторы и все `extra_plugins` в отдельные `failure_areas` и использует чистые фабрики плагинов с `optional_requires`.
   - `serve_personal_assistant.py` подключает опциональный `SERAFIMA_OVERLAY_MODULE`, выбирает движок `SERAFIMA_AGENT_ENGINE` и безопасно досеивает знания.
   - `ops/check-public-hygiene.py` проверяет рабочее дерево и всю историю git на утечки доменов, ключей, внутренних индексов и служебных трейлеров.
   - `Dockerfile` (non-root, `python:3.13-slim`), `docker-compose.yml` и матрица CI `.github/workflows/ci.yml` (`ubuntu-latest`, `macos-latest`, `windows-latest`, `hygiene`, `docker`).

4. **Клиенты (`desktop/`, `firmware/stackchan/`)**
   - `desktop/`: единственный бинарь `serafima-tray` (Tauri 2 + Vue 3 + Rust: поповер, мини-виджет, настройки, предпросмотр черновиков Action Gate), единый кроссплатформенный модуль `src/fs_guard.rs` (`#[cfg(unix)]` / `#[cfg(windows)]`), `libc` только под Unix, локальный крейт `crates/serafima-protocol` для TLS-pinning и протокола связи. На macOS дополнительно собирается системный виджет `native-widget`.
   - `firmware/stackchan/`: прошивка ESP32 (PlatformIO) для настольного компаньона.

5. **Оценка качества (`evals/`, `docs/adr/`)**
   - `evals/` объединяет `engine_bench`, `rag_memory_bench`, `safety_action_gate_bench` и `silence_triage_bench` (`bash scripts/run-evals.sh`, опциональный `--live-llm`).
   - Обоснование ключевых компромиссов зафиксировано в [ADR-001..005](docs/adr/).

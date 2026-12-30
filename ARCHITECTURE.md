# Архитектура Serafima 1.0.0

## Границы слоёв

1. Платформа (`platform/host`, `platform/sdk`)
   - `platform/host` исполняет профиль композиции, проверяет обязательные (`requires`) и опциональные (`optional_requires`) привязки, изолирует падения внешних интеграций и overlay-плагинов через `failure_areas` и ведёт буферизованный асинхронный `TraceStore` (SQLite WAL с фоновым writer-потоком, сбросом на чтении/`finish_call`/`close` и флагом `SERAFIMA_HOST_TRACE_SYNC` для синхронного режима). В модуле `platform/host/src/backend/infrastructure/runtime/observability.py` реализованы `summarize_metrics`, `export_jsonl` и `export_otlp_json` (утилита `scripts/export-traces.py`). По умолчанию `store_payloads=False`, поэтому промпты и тела запросов в трейсы не попадают.
   - `serafima-plugin-api` содержит базовые типы контрактов, `ConfigError`, `ServiceError`, `PluginEnv` и канонический JSON.
   - `serafima-plugin-sdk`:
     - `action_gate.py` и `contracts/action_gate.py` - доменно-независимый двухфазный `ActionGate` (`preview_token`, канонический SHA-256 `content_hash`, независимый критик по правилам, атомарный `CommandReceiptStore`, состояние `outcome_unknown` при обрыве после отправки). Доменные промпты критика находятся в `integration-gitlab`, `integration-jira` и `integration-sentry`.
     - `agent_runtime.py` - общие примитивы выполнения для обоих движков агента.
     - `contracts/schemas.py` - типизированный слой Pydantic v2 (`extra="forbid"`) и экспорт JSON Schema для ключевых контрактов.
     - `bindings.py` - хелперы `has_binding`, `bind_caller`, `optional_caller` и `wait_stop_or_wake`.
     - `citations.py` - проверка обоснованности URL-ссылок в ответах (`verify_groundedness`).
     - `file_lock.py` и `fs_security.py` - кроссплатформенный слой (`fcntl` / `msvcrt`, права `0o700` / `0o600` / `O_NOFOLLOW` / `dir_fd` на Unix и безопасные проверки без POSIX-вызовов на Windows, платформенные каталоги данных и фолбэк обработчиков сигналов).
     - `contracts/memory.py` (`MEMORY_ENGINE_ENTRY_POINT_GROUP = "serafima.memory_engines"`, `discover_memory_engines()`, `MemoryReranker`, `MemoryEmbedder`), `clients/memory.py`, `connection_store.py`, `credential_v2.py`, `sqlite_store.py`, `http_pool.py` и `tools_provider.py`.
   - `platform/host`, `platform/sdk` и `plugins/client-gateway` не импортируют конкретные интеграции и не зависят от них в `pyproject.toml`. Это проверяет `product/tests/test_architecture_invariants.py`.

2. Плагины (`plugins/`, 19 пакетов)
   - Движки агента переключаются переменной `SERAFIMA_AGENT_ENGINE=langgraph|basic` за общим контрактом `agent.execute.v1`:
     - `agent-langgraph` (дефолт в проде) - `StateGraph` на LangGraph с `AsyncSqliteSaver` (`checkpoints.sqlite3`) и проверкой бюджетов. Контракты HITL (`interrupt` / `Command(resume=...)`) и UI-пакет `plugins/agent-langgraph/src/serafima_agent_langgraph/resources/contributions.toml` (`graph`, `checkpoints`, `resume` с `CommandReceiptStore`) реализованы и проверены в тестах и `evals/engine_bench.py`, но в прод-чате `assistant` пока вызывает только `agent.execute.v1` (`interrupt_before_tools=[]`).
     - `agent-basic` (fallback) - минимальный цикл без внешних агентных фреймворков.
   - Модель:
     - `model-openai-compat` - адаптер на базе `openai.AsyncOpenAI` для любого OpenAI-совместимого endpoint (OpenAI, OpenRouter, Ollama, vLLM, GLM): опциональный `credential_env`, проверка дублей `tool_call_id` на wire-уровне, контракт `model.complete.v0` (с опциональным `stream_push` -> `text.stream` -> `tray://text-stream`) и контракт `model.embed.v1` (пока не привязан в профиле к движку памяти).
   - Память и контекст:
     - `memory-ledger` - append-only журнал в SQLite WAL с Ingestion Gate (`sanitize.py`: удаление bidi/control символов, маскирование секретов, защита от петли по `recall_tag`, извлечение сущностей).
     - `memory-engine-fts` - сменный движок слоя 2 (entry point `serafima.memory_engines` = `"fts"`), перестраиваемая поисковая проекция (`reset_projection` + `apply_batch`) с режимами `embedding_mode="off"|"local"`, SQLite FTS5 (BM25 + RU/EN стоп-слова), сущностями, 3-канальным RRF-слиянием и программным хуком `MemoryReranker` (в конфиг плагина пока не выведен). Режим `embedding_mode="remote"` явно бросает `NotImplementedError`.
     - `company-context` - разрешение markdown-знаний, правил и навыков (`resources/skills/` и `knowledge_dir/skills/`).
   - Диалог, проактивность, инструменты и шлюз:
     - `assistant` - ведение диалогов (ограниченная стартовая проверка целостности по активным, недоставленным и последним 50 ходам на диалог, `SERAFIMA_ASSISTANT_FULL_VERIFY=1` и `verify_full_integrity()` для полного скана, опциональная привязка `process`), сбор контекста и вырезание неподтверждённых URL через `citations.py` (`strip_ungrounded_urls=True`).
     - `suggestions` - лента карточек, режим тишины, дедупликация, замена ревизий и журнал обратной связи.
     - `tools-router` - маршрутизация инструментов (`tools.list.v2`, `tools.call.v1`) и MCP-адаптер (`mcp_adapter.py`) на официальном `mcp` SDK (`stdio_client` и `streamable_http_client` с изоляцией `anyio` cancel scope в выделенной owner-задаче, включается через `SERAFIMA_MCP_SERVERS_JSON`). Инструменты внешних MCP-серверов вызываются напрямую и не проходят через `ActionGate`.
     - `ui-catalog` - декларативные формы, представления и контракт JSON Schema настроек (`ui.settings.schema.v1`).
     - `client-gateway` - WSS API для системного трея и внешних клиентов (`settings.schema` RPC реализован на сервере и пока не используется в `serafima-tray`, `CredentialSourceSpec`, события `text.stream`).
   - 7 коннекторов: `integration-gitlab`, `integration-jira`, `integration-confluence`, `integration-sentry`, `integration-mail-calendar`, `integration-telegram`, `bridge-stackchan`. Интерактивная запись во внешние системы в `integration-gitlab`, `integration-jira` и `integration-sentry` выполняется через `ActionGate`. Явные исключения вне `ActionGate`: опциональная автопубликация GitLab Watcher (`auto_publish`, использует `WatchStore.reserve_publication`), внешние MCP-инструменты и команды TTS/WS в `bridge-stackchan`.
   - Пример: `examples/formatter`.

3. Продуктовая композиция и эксплуатация (`product/`, `Dockerfile`, `docker-compose.yml`)
   - `composition/personal_assistant.py` собирает профиль `personal_assistant` (с поддержкой `memory_engine_provider` для подмены слоя 2 памяти), изолирует внешние коннекторы и все `extra_plugins` в отдельные `failure_areas` и использует `optional_requires` для необязательных привязок.
   - `settings.py` (`SerafimaSettings` на `pydantic-settings`) задаёт единую валидируемую конфигурацию и `resolve_memory_engine()`.
   - `serve_personal_assistant.py` подключает опциональный `SERAFIMA_OVERLAY_MODULE`, выбирает движок `SERAFIMA_AGENT_ENGINE` и безопасно досеивает знания.
   - `ops/check-public-hygiene.py` проверяет рабочее дерево и историю git на секреты, ключи, внутренние PyPI-индексы и служебные трейлеры. Правила конкретной организации подключаются отдельно через `SERAFIMA_PRIVATE_HYGIENE_RULES`.
   - Соответствие требований и возможностей описано в `docs/architecture/{requirements,capabilities}.toml` и проверяется в `product/tests/test_architecture_invariants.py`.
   - `Dockerfile` (non-root, `python:3.13-slim`, без dev/test зависимостей), `docker-compose.yml` и матрица CI `.github/workflows/ci.yml` (`ubuntu-latest`, `macos-latest`, `windows-latest`, `hygiene`, `docker`).

4. Клиенты (`desktop/`, `firmware/stackchan/`)
   - `desktop/` содержит бинарь `serafima-tray` (Tauri 2 + Vue 3 + Rust: поповер, мини-виджет, настройки, предпросмотр черновиков `ActionGate`), кроссплатформенный модуль `src/fs_guard.rs` (`#[cfg(unix)]` / `#[cfg(not(unix))]`), `libc` только под Unix и локальный крейт `crates/serafima-protocol` для TLS-pinning и протокола связи. На macOS дополнительно собирается системный виджет `native-widget`.
   - `firmware/stackchan/` содержит прошивку ESP32 (PlatformIO) для настольного компаньона.

5. Оценка качества (`evals/`, `docs/adr/`)
   - `evals/` объединяет `engine_bench`, `rag_memory_bench`, `safety_action_gate_bench`, `silence_triage_bench` и `chaos_proxy` (`bash scripts/run-evals.sh`, опциональный `--live-llm`).
   - Обоснование ключевых компромиссов зафиксировано в [ADR-001..005](docs/adr/).

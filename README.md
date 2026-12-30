# Serafima 1.0.0

Локальный инженерный ассистент с модульным `Host`, изоляцией отказов, двухфазным `ActionGate` для операций записи, двумя сменными движками агента (`agent-langgraph` и `agent-basic`), гибридной событийной памятью с проверкой URL-цитат, инструментами MCP и клиентом в системном трее (`serafima-tray` на Tauri 2 и Vue 3).

Ассистент работает локально без облачных ключей в демо-режиме, подключается к любому OpenAI-совместимому API (OpenAI, OpenRouter, Ollama, vLLM, GLM) и запускается в Docker.

## Архитектура

```mermaid
flowchart LR
  Tray["serafima-tray (Tauri 2 + Vue 3)"] -->|"WSS + TLS pin"| GW["client-gateway"]
  Stack["firmware/stackchan (ESP32)"] -->|"WebSocket"| Bridge["bridge-stackchan"]
  GW --> Assistant["assistant + suggestions"]
  Assistant --> Engine{"SERAFIMA_AGENT_ENGINE"}
  Engine -->|"langgraph (default)"| LG["agent-langgraph (StateGraph + SQLite)"]
  Engine -->|"basic (fallback)"| Basic["agent-basic"]
  Basic --> Model["model-openai-compat (openai.AsyncOpenAI + stream_push)"]
  LG --> Model
  Basic --> Tools["tools-router (+ mcp SDK)"]
  LG --> Tools
  Tools -->|"read + optional MCP"| Conn["7 коннекторов (gitlab, jira, confluence, sentry, mail-calendar, telegram, stackchan)"]
  GW -->|"write (preview/confirm)"| Catalog["ui-catalog"]
  Catalog --> Gate["ActionGate (в gitlab, jira, sentry)"]
  Gate --> Conn
  Assistant --> Ctx["company-context + tools-router"]
  Ctx --> Mem["memory-ledger -> serafima.memory_engines (fts: BM25 + RRF)"]
  Host["platform/host (failure_areas, optional_requires, async TraceStore)"] -.->|"управляет"| Assistant
```

### Граф состояний `agent-langgraph`

Топология экспортируется плагином через контракт `agent.graph.mermaid.v1`:

```mermaid
flowchart TD
  start_node(["__start__"]) --> prepare_context["prepare_context"]
  prepare_context --> call_model["call_model"]
  call_model -.->|"tool_calls"| budget_guard["budget_guard"]
  budget_guard --> hitl_gate["hitl_gate (HITL interrupt)"]
  hitl_gate --> execute_tools["execute_tools"]
  execute_tools --> call_model
  call_model -.->|"stop"| finalize["finalize"]
  finalize --> end_node(["__end__"])
```

## Быстрый старт

1. Офлайн-демо без ключей и внешних сервисов для обоих движков:

```bash
SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_MODEL_BASE_URL= SERAFIMA_AGENT_ENGINE=basic product/.venv/bin/python scripts/run-personal-assistant-demo.py --smoke
SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_MODEL_BASE_URL= SERAFIMA_AGENT_ENGINE=langgraph product/.venv/bin/python scripts/run-personal-assistant-demo.py --smoke
```

2. Локальный запуск с OpenAI-совместимой моделью (для Ollama и vLLM ключ не требуется). Параметры WSS-шлюза (`SERAFIMA_NEXT_SERVER_ID`, `SERAFIMA_NEXT_BEARER`, `SERAFIMA_NEXT_TLS_CERT`, `SERAFIMA_NEXT_TLS_KEY`) описаны в `product/settings.py` и `docker-compose.yml`:

```bash
SERAFIMA_MODEL_BASE_URL=http://localhost:11434/v1 SERAFIMA_MODEL_NAME=qwen2.5:7b SERAFIMA_AGENT_ENGINE=langgraph product/.venv/bin/python product/serve_personal_assistant.py
```

3. Запуск в Docker Compose (перед стартом задайте `SERAFIMA_NEXT_SERVER_ID`, `SERAFIMA_NEXT_BEARER` и смонтируйте TLS-файлы для `SERAFIMA_NEXT_TLS_CERT` и `SERAFIMA_NEXT_TLS_KEY`, перечисленные в `docker-compose.yml`):

```bash
docker compose up --build
```

Для быстрой проверки (гигиена, инварианты, тесты SDK и офлайн `evals/`):

```bash
make check-fast
make test-pkg PKG=agent-langgraph
```

Для полной проверки (SDK, все плагины, тесты на `Host`, оба smoke-сценария, `evals/`, `mypy`, `flake8`, `black` и при наличии `node_modules` проверки `serafima-tray`):

```bash
make check
```

## Воспроизводимые проверки (`evals/`)

Стенд запускается одной командой без сети и ключей. Флаг `--live-llm` дополнительно прогоняет `engine_bench` на живой OpenAI-совместимой модели:

```bash
bash scripts/run-evals.sh
```

Актуальный прогон на `1.0.0` (macOS, Python 3.13, `python -m evals.run_all`):

| Стенд | Вариант | Ключевые метрики |
| --- | --- | --- |
| engine_bench | agent-basic | pass_rate=1.00, avg_steps=1.67, p50=0.093ms, p95=0.143ms, cold_start=76.98ms, rss=31.23MB |
| engine_bench | agent-langgraph | pass_rate=1.00, avg_steps=1.67, p50=8.413ms, p95=8.616ms, cold_start=367.7ms, rss=80.95MB, hitl_resume=True |
| rag_memory_bench | FTS5-only (10 записей / 8 запросов) | Recall@5=0.67, MRR=0.67, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.37ms |
| rag_memory_bench | Hybrid RRF (10 записей / 8 запросов) | Recall@5=1.00, MRR=1.00, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.565ms |
| safety_action_gate_bench | ActionGate (n=4/4 mock) | blocked=1.00, tamper_reject=1.00, idempotency=1.00, post_drop_safe=1.00, false_positive=0.00 |
| silence_triage_bench | Suggestions (n=200/16u, contract) | supersede=1.00, urgent_recall=1.00, silent_suppressed=1.00, false_alarm=0.00, dedup=56, quiet=True |
| chaos_proxy | Chaos & Replay | pass=10/10, fail_closed=1.00, elapsed=1316.02ms |

Это локальные синтетические тесты контрактов, задержек и отказов без внешних вызовов LLM. `safety_action_gate_bench` использует mock substring-критика (по Rule of Three верхняя граница для `0/4` равна 75%), а `silence_triage_bench` проверяет детерминированную логику хранилища `SuggestionsService` (дедупликация, замена ревизий, `silent_status`, `quiet_mode`, `reconcile_source`), а не классификаторы срочности в коннекторах. Протокол внешней оценки и ограничения малых выборок описаны в [docs/experiments/README.md](docs/experiments/README.md).

## Карта модулей

- `platform/host/` - локальный `Host` с валидацией композиции, `failure_areas`, `requires` и `optional_requires`, буферизованным асинхронным `TraceStore` (SQLite WAL, `SERAFIMA_HOST_TRACE_SYNC` для синхронного режима) и экспортом JSONL / OpenTelemetry JSON (`scripts/export-traces.py`).
- `platform/sdk/` - пакеты `serafima-plugin-api` и `serafima-plugin-sdk` (`action_gate.py`, `agent_runtime.py`, `bindings.py`, `citations.py`, `connection_store.py`, `contracts/schemas.py`, `serafima.memory_engines`, `MemoryReranker`, `file_lock.py`, `fs_security.py`, `http_pool.py`, `sqlite_store.py`, `tools_provider.py`).
- `plugins/` - 19 плагинов:
  - Движки агента: `agent-langgraph` (дефолт в проде; UI-запросы `graph`/`checkpoints` и HITL `resume` реализованы как контракты и пока не подключены к `serafima-tray` / `assistant`), `agent-basic` (облегчённый fallback).
  - Модель: `model-openai-compat` на `openai.AsyncOpenAI` (`model.complete.v0` с опциональным `stream_push` -> `text.stream`, контракт `model.embed.v1` реализован и пока не привязан к движку памяти).
  - Память и контекст: `memory-ledger` -> `serafima.memory_engines` (`memory-engine-fts` с программным хуком `MemoryReranker`, пока не выведенным в конфиг плагина), `company-context` (знания, правила и встроенные `skills/`).
  - Диалог, проактивность, инструменты и шлюз: `assistant` (включая проверку URL-цитат `citations.py`), `suggestions`, `tools-router` (`tools.list.v2`, `tools.call.v1`, MCP `stdio` и streamable HTTP), `ui-catalog` (контракт `ui.settings.schema.v1`), `client-gateway` (RPC `settings.schema` реализован и пока не используется в `serafima-tray`, `CredentialSourceSpec`, `text.stream`).
  - 7 коннекторов: `integration-gitlab`, `integration-jira`, `integration-confluence`, `integration-sentry`, `integration-mail-calendar`, `integration-telegram`, `bridge-stackchan`.
  - Пример: `examples/formatter`.
- `product/` - профиль `composition/personal_assistant.py`, конфигурация `settings.py` (`pydantic-settings`), точка входа `serve_personal_assistant.py`, стартовые знания, проверка публичной гигиены `ops/check-public-hygiene.py`, демо и тесты на `Host`.
- `desktop/` - клиент `serafima-tray` (Tauri 2 + Vue 3 + Rust), кроссплатформенный `src/fs_guard.rs`, крейт `crates/serafima-protocol` и системный виджет `native-widget` для macOS.
- `firmware/stackchan/` - прошивка ESP32 (PlatformIO) для настольного компаньона.
- `evals/` - стенд оценки и раннер `scripts/run-evals.sh`.
- `docs/adr/` - архитектурные решения (ADR-001..005).
- `scripts/` - единые точки входа (`dev-check.sh`, `run-evals.sh`, `export-traces.py`, `run-personal-assistant-demo.py`, `deploy-personal-pi.sh`).

## Подключение внешнего overlay-модуля

Приватные правила, дефолты и дополнительные плагины подключаются через переменную `SERAFIMA_OVERLAY_MODULE` (например `my_overlay.overlay`) с опциональными функциями:

- `get_overlay_defaults() -> Mapping[str, str]` - значения по умолчанию, которые не перезаписывают явно заданные переменные окружения.
- `get_overlay_knowledge_dir() -> Path | None` - каталог знаний для безопасного досеивания в `SERAFIMA_KNOWLEDGE_DIR`.
- `get_overlay_plugins()` - записи `(instance_id, Provider)` или `(instance_id, Provider, bindings)`, запускаемые в отдельных `failure_areas`.

## Архитектурные решения (ADR)

- [ADR-001: Локальный Host, изоляция отказов и опциональные зависимости плагинов](docs/adr/001-plugin-host-and-fault-isolation.md)
- [ADR-002: Два движка агента - собственный цикл vs LangGraph (и сравнение с PydanticAI)](docs/adr/002-custom-loop-vs-langgraph.md)
- [ADR-003: Action Gate и граница доверия для внешних действий](docs/adr/003-action-gate-and-trust-boundary.md)
- [ADR-004: Событийная гибридная память (Ledger + RRF) и проверка цитат](docs/adr/004-event-sourced-hybrid-memory.md)
- [ADR-005: Кроссплатформенный tray-клиент, совместимый адаптер модели и MCP](docs/adr/005-cross-platform-desktop-and-mcp.md)

## Дополнительно

- [ARCHITECTURE.md](ARCHITECTURE.md)
- [CONTRIBUTING.md](CONTRIBUTING.md)
- [ROADMAP.md](ROADMAP.md)
- [CHANGELOG.md](CHANGELOG.md)
- [docs/experiments/README.md](docs/experiments/README.md)
- [LICENSE](LICENSE)

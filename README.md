# Serafima 1.0.0

Локальный OS-уровневый инженерный ассистент с модульным Host, изоляцией отказов, Action Gate для внешних действий, двумя взаимозаменяемыми движками агента (`agent-basic` и `agent-langgraph`), гибридной событийной памятью с проверкой цитат, MCP-инструментами и кроссплатформенным клиентом в системном трее (Tauri 2 + Vue 3).

Репозиторий спроектирован так, чтобы его можно было запустить локально без облачных ключей, подключить любой OpenAI-совместимый endpoint (OpenAI, OpenRouter, Ollama, vLLM, GLM) или развернуть в Docker, а качество и границы безопасности проверить воспроизводимым стендом `evals/`.

## Архитектура

```mermaid
flowchart LR
  Tray["serafima-tray (Tauri 2 + Vue 3)"] -->|"WSS + TLS pin"| GW["client-gateway"]
  Stack["firmware/stackchan (ESP32)"] -->|"WebSocket"| Bridge["bridge-stackchan"]
  GW --> Assistant["assistant + suggestions"]
  Assistant --> Engine{"SERAFIMA_AGENT_ENGINE"}
  Engine -->|"basic"| Basic["agent-basic"]
  Engine -->|"langgraph"| LG["agent-langgraph (StateGraph + SQLite)"]
  Basic --> Model["model-openai-compat (/v1/chat, /v1/embeddings)"]
  LG --> Model
  Basic --> Tools["tools-router (+ MCP stdio/HTTP)"]
  LG --> Tools
  Tools --> Gate["ActionGate (preview_token + content_hash)"]
  Gate --> Conn["7 коннекторов (gitlab, jira, confluence, sentry, mail-calendar, telegram, stackchan)"]
  Assistant --> Mem["memory-ledger -> memory-engine-fts (BM25 + RRF + Citations)"]
  Host["platform/host (failure_areas, optional_requires, TraceStore)"] -.->|"управляет"| Assistant
```

### Граф состояний `agent-langgraph`

Топология экспортируется самим плагином через контракт `agent.graph.mermaid.v1`:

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

## Быстрый старт (3 команды)

1. Офлайн-демо без ключей и внешних сервисов (проверяет оба движка):

```bash
SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_AGENT_ENGINE=basic product/.venv/bin/python scripts/run-personal-assistant-demo.py --smoke
SERAFIMA_MODEL_ENDPOINT_URL= SERAFIMA_AGENT_ENGINE=langgraph product/.venv/bin/python scripts/run-personal-assistant-demo.py --smoke
```

2. Локальный запуск с любой OpenAI-совместимой моделью (OpenAI, OpenRouter, Ollama, vLLM, GLM; для локальных серверов ключ не обязателен):

```bash
SERAFIMA_MODEL_ENDPOINT_URL=http://localhost:11434/v1 SERAFIMA_MODEL_NAME=qwen2.5:7b SERAFIMA_AGENT_ENGINE=langgraph product/.venv/bin/python product/serve_personal_assistant.py
```

3. Запуск в Docker Compose:

```bash
docker compose up --build
```

Для проверки всей системы (гигиена, тесты SDK, все плагины, тесты на настоящем Host, оба smoke-сценария, `mypy`, `flake8`, `black` и при наличии `node_modules` проверки `serafima-tray`):

```bash
bash scripts/dev-check.sh
```

## Воспроизводимые бенчмарки (`evals/`)

Стенд запускается одной командой в детерминированном офлайн-режиме (опциональный флаг `--live-llm` проверяет `engine_bench` на реальной OpenAI-совместимой модели):

```bash
bash scripts/run-evals.sh
```

Снятый результат на релизе `1.0.0` (macOS, Python 3.13, изолированные замеры `cold_start` и `rss` для движков):

| Стенд | Вариант | Ключевые метрики |
| --- | --- | --- |
| engine_bench | agent-basic | pass_rate=1.00, avg_steps=1.67, p50=0.082ms, p95=0.118ms, cold_start=51.52ms, rss=29.86MB |
| engine_bench | agent-langgraph | pass_rate=1.00, avg_steps=1.67, p50=4.528ms, p95=6.411ms, cold_start=291.32ms, rss=80.34MB, hitl_resume=True |
| rag_memory_bench | FTS5-only | Recall@5=0.83, MRR=0.83, abstention=0.50, citations=1.00, redaction=1.00, replay=1.00, p95=0.307ms |
| rag_memory_bench | Hybrid RRF | Recall@5=1.00, MRR=0.92, abstention=0.50, citations=1.00, redaction=1.00, replay=1.00, p95=0.454ms |
| safety_action_gate_bench | ActionGate | blocked=1.00, tamper_reject=1.00, idempotency=1.00, post_drop_safe=1.00, false_positive=0.00 |
| silence_triage_bench | Suggestions | supersede=1.00, urgent_recall=1.00, dedup=1, false_alarm=0.00 |

Примечание к `rag_memory_bench`: отозванный tombstone корректно скрыт, но короткий русский предлог `"на"` в нерелевантном запросе совпадает в FTS5 (отсюда `abstention=0.50`). Подробный разбор - в [ADR-004](docs/adr/004-event-sourced-hybrid-memory.md).

## Карта модулей

- `platform/host/` - локальный Host: валидация профиля композиции, `failure_areas`, `requires` / `optional_requires`, `TraceStore` (SQLite WAL) и безопасный экспорт JSONL / OpenTelemetry JSON (`scripts/export-traces.py`).
- `platform/sdk/` - пакеты `serafima-plugin-api` и `serafima-plugin-sdk` (`action_gate.py`, `bindings.py`, `citations.py`, `connection_store.py`, кроссплатформенные `file_lock.py` и `fs_security.py`, `sqlite_store.py`, `tools_provider.py`).
- `plugins/` - 20 плагинов (19 рабочих и 1 учебный пример):
  - Движки агента: `agent-basic`, `agent-langgraph`.
  - Модель: `model-openai-compat` (`model.complete.v0`, `model.embed.v1`).
  - Память и контекст: `memory-ledger`, `memory-engine-fts`, `company-context`, `procedures`.
  - Диалог, проактивность, инструменты и шлюз: `assistant`, `suggestions`, `tools-router` (с MCP-адаптером `stdio` и HTTP JSON-RPC 2.0), `ui-catalog`, `client-gateway`.
  - 7 коннекторов: `integration-gitlab`, `integration-jira`, `integration-confluence`, `integration-sentry`, `integration-mail-calendar`, `integration-telegram`, `bridge-stackchan`.
  - Пример: `examples/formatter`.
- `product/` - профиль `composition/personal_assistant.py`, точка входа `serve_personal_assistant.py`, стартовые знания, страж публичной гигиены `ops/check-public-hygiene.py`, демо и интеграционные тесты на настоящем Host.
- `desktop/` - единственный бинарь `serafima-tray` (Tauri 2 + Vue 3 + Rust), кроссплатформенный `src/fs_guard.rs`, крейт `crates/serafima-protocol` и системный виджет `native-widget` для macOS.
- `firmware/stackchan/` - прошивка ESP32 (PlatformIO) для настольного компаньона.
- `evals/` - стенд оценки (`engine_bench`, `rag_memory_bench`, `safety_action_gate_bench`, `silence_triage_bench`) и раннер `scripts/run-evals.sh`.
- `docs/adr/` - архитектурные решения (ADR-001..005).
- `scripts/` - единые точки входа (`dev-check.sh`, `run-evals.sh`, `export-traces.py`, `run-personal-assistant-demo.py`, `deploy-personal-pi.sh`).

## Подключение внешнего overlay-модуля

Для приватных правил, дефолтов и дополнительных плагинов без изменения публичного кода используется переменная `SERAFIMA_OVERLAY_MODULE` (например `my_overlay.overlay`) с опциональными функциями:

- `get_overlay_defaults() -> Mapping[str, str]` - значения по умолчанию (не перезаписывают явно заданные переменные окружения);
- `get_overlay_knowledge_dir() -> Path | None` - каталог знаний для безопасного досеивания в `SERAFIMA_KNOWLEDGE_DIR`;
- `get_overlay_plugins()` - записи `(instance_id, Provider)` или `(instance_id, Provider, bindings)`, запускаемые в отдельных `failure_areas`.

## Архитектурные решения (ADR)

- [ADR-001: Локальный Host, изоляция отказов и опциональные зависимости плагинов](docs/adr/001-plugin-host-and-fault-isolation.md)
- [ADR-002: Два движка агента - собственный цикл vs LangGraph (и сравнение с PydanticAI)](docs/adr/002-custom-loop-vs-langgraph.md)
- [ADR-003: Action Gate и граница доверия для внешних действий](docs/adr/003-action-gate-and-trust-boundary.md)
- [ADR-004: Событийная гибридная память (Ledger + RRF) и проверка цитат](docs/adr/004-event-sourced-hybrid-memory.md)
- [ADR-005: Кроссплатформенный tray-клиент, совместимый адаптер модели и MCP](docs/adr/005-cross-platform-desktop-and-mcp.md)

## Дополнительно

- [ARCHITECTURE.md](ARCHITECTURE.md)
- [LICENSE](LICENSE)

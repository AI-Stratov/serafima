# Дорожная карта Serafima

План развития публичной версии `1.0.0` и следующих релизов.

## Реализовано в 1.0.0

- Локальный `Host` с `failure_areas`, `optional_requires` и буферизованным асинхронным `TraceStore` (экспорт в JSONL и OTLP JSON).
- Два сменных движка агента за единым контрактом `agent.execute.v1`: `agent-langgraph` (дефолт в проде, `StateGraph`, `AsyncSqliteSaver`, budget guard; контракты HITL `interrupt` и UI-запросы `graph`/`checkpoints`/`resume` реализованы и пока не подключены в `serafima-tray` / `assistant`) и `agent-basic` (облегчённый fallback).
- Адаптер модели `model-openai-compat` на `openai.AsyncOpenAI` (`model.complete.v0` с опциональным `stream_push` -> `text.stream` -> `tray://text-stream`, опциональный ключ, отклонение дублей `tool_call_id`; контракт `model.embed.v1` реализован и пока не привязан к движку памяти).
- Двухслойный контур событийной памяти (`memory-ledger` -> сменные `serafima.memory_engines`, по умолчанию `memory-engine-fts` с 3-канальным RRF, RU/EN стоп-словами, программным хуком `MemoryReranker` и проверкой URL-цитат `citations.py`).
- Доменно-независимый `ActionGate` (для интерактивной записи в `gitlab`, `jira`, `sentry`), `tools-router` (`tools.list.v2`, `tools.call.v1`, официальный `mcp` SDK для `stdio` и streamable HTTP) и 7 коннекторов с изоляцией отказов.
- Типизированная конфигурация `product/settings.py` (`pydantic-settings`), контракты JSON Schema `ui.settings.schema.v1` и `settings.schema` RPC (подключение в `serafima-tray` запланировано), Pydantic v2 контракты `contracts/schemas.py` и единые навыки в `company-context`.
- Клиент `serafima-tray` (Tauri 2 + Vue 3 + `src/fs_guard.rs` + macOS `native-widget`), Docker Compose и CI-матрица `ubuntu-latest` / `macos-latest` / `windows-latest`.
- Графы `docs/architecture/{requirements,capabilities}.toml` с автопроверками инвариантов, 5 ADR в `docs/adr/` и воспроизводимый офлайн-стенд `evals/` включая `chaos_proxy.py`.

## Ближайшие шаги

- Подключение реализованных контрактов `agent-langgraph` (HITL `interrupt`/`resume`, `graph`/`checkpoints`), `ui.settings.schema.v1` / `settings.schema` RPC и `model.embed.v1` в прод-чат, `memory-engine-fts` и `serafima-tray`.
- Подтверждение зелёной 3-ОС матрицы GitHub Actions (`ubuntu-latest`, `macos-latest`, `windows-latest`) и усиление проверок `fs_guard.rs` под Windows (file ID, reparse point, DACL).
- Разовый внешний срез на `AgentDojo`, `BFCL` Multi-Turn, retrieval-only `LongMemEval_S` и `ALCE`/`RAGBench` с локальным мультиязычным NLI-верификатором по протоколу [docs/experiments/README.md](docs/experiments/README.md).

## Следующие версии

- В `1.1.x` появятся `CODEOWNERS`, webhooks GitLab и расширение калиброванного режима `auto` в `ActionGate` с замером `ASR` и `over-refusal`.
- В `2.0.0` добавятся сменные движки памяти поверх `memory-ledger` (графовые, векторные и компактные Cross-Encoder реранкеры и NLI-верификаторы с экспортом в ONNX INT8).

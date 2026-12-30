# Дорожная карта Serafima

Единый план доведения до публичного релиза `1.0.0` (Маршрут 2: полная чистка, переход на стандартные SDK и рыночные фреймворки при сохранении плагинной архитектуры и сменной памяти, затем финальный проход энтропийного рефакторинга).

## Готово к 2026-12-30

- Локальный `Host` с `failure_areas`, `optional_requires` и буферизованным асинхронным `TraceStore` (JSONL / OTLP JSON).
- Два сменных движка агента за единым контрактом `agent.execute.v1`: `agent-langgraph` (прод-дефолт: `StateGraph`, `AsyncSqliteSaver`, budget guard, HITL `interrupt`, UI-запросы `graph`/`checkpoints` и `resume`) и `agent-basic` (облегчённый fallback).
- Адаптер модели `model-openai-compat` на `openai.AsyncOpenAI` (`model.complete.v0`, потоковый `model.complete.v1` -> `tray://text-stream`, `model.embed.v1`, опциональный ключ, отклонение дублей `tool_call_id`).
- Чистый 2-слойный контур событийной памяти (`memory-ledger` -> сменные `serafima.memory_engines`, по умолчанию `memory-engine-fts` с 3-канальным RRF, RU/EN стоп-словами, хуком `MemoryReranker` и строгим `citations.py`).
- Доменно-независимый `ActionGate`, `tools-router` на официальном `mcp` SDK (`stdio` + streamable HTTP) и 7 коннекторов с изоляцией отказов.
- `CLEAN-01` + `CORP-01`: удалён ~21.6k LOC мёртвого кода (FastAPI/DI/CLI web-shell, `gitlab rechecks*`, мёртвый `desktop/` Rust+Vue, `CorpOverlayPlugin`, demo отвязан от `product/tests`, чистый `Dockerfile` и `firmware/stackchan/`, кроссплатформенные шимы `scripts/`).
- `UNIV-01` + `UNIV-02`: `product/settings.py` (`pydantic-settings`), плоский JSON Schema `ui.settings.schema.v1` + `settings.schema` RPC, Pydantic v2 контракты `contracts/schemas.py`, ограниченная стартовая проверка `assistant` + опциональный `process`, слияние `procedures` -> `company-context` skills.
- `REFACTOR-FINAL`: закрыт проход энтропийного рефакторинга (единый `SerafimaSettings` и порядок чтения секрет-файлов, канонический SDK-санитайзер вместо 5 локальных клонов, дедупликация проекции `rule`/`correction` в `memory-engine-fts`, сведение `contracts/schemas.py` к 1:1 паритету с `contracts/memory.py`).
- `REL-01`: проведён слепой предрелизный аудит (4 роли), подтверждённые P0/P1 правки внесены и проверены, выпущен тег `v1.0.0`.
- Кроссплатформенный `serafima-tray` (Tauri 2 + Vue 3 + `src/fs_guard.rs` + macOS `native-widget`), Docker Compose и CI-матрица `ubuntu-latest` / `macos-latest` / `windows-latest`.
- Графы `docs/architecture/{requirements,capabilities}.toml` с фитнес-функциями, 5 ADR в `docs/adr/` и воспроизводимый офлайн-стенд `evals/` с детерминированным L0 Chaos & Trace-Replay прокси (`evals/chaos_proxy.py`, `ENV-02`).

## После тега `v1.0.0` (активная очередь)

1. **`PLAT-01`:** подтверждение зелёной 3-ОС матрицы GitHub Actions (`ubuntu-latest`, `macos-latest`, `windows-latest`) и доусиление Windows `fs_guard.rs` (file ID / reparse point / DACL).
2. **`BENCH-01-LITE`:** разовый внешний срез (`AgentDojo`, `BFCL` Multi-Turn, retrieval-mediated `LongMemEval_S`, `ALCE`/`RAGBench` с локальным NLI) по протоколу [docs/experiments/README.md](docs/experiments/README.md) (рекомендуется отделить `MEM-2.0`/курсовые оценки от релиза `1.0.0`).

## После готовности всех систем

- `1.1.x`: `CODEOWNERS`, webhooks GitLab и расширение калиброванного режима `auto` в `ActionGate` с замером `ASR` и `over-refusal`.
- `2.0.0`: сменные движки памяти поверх `memory-ledger` (графовые, векторные и компактные дообученные Cross-Encoder реранкеры / NLI-верификаторы с экспортом в ONNX INT8).

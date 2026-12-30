# Журнал изменений Serafima

## `[1.0.0] - 2026-12-31`

### Добавлено
- Движок `plugins/agent-langgraph` как прод-дефолт (`StateGraph`, `AsyncSqliteSaver`, budget guard, HITL `interrupt`, UI-контракты `graph`/`checkpoints`/`resume`) и переключатель `SERAFIMA_AGENT_ENGINE=langgraph|basic`.
- Гибридный 3-канальный поиск RRF (BM25 + сущности + векторы), сменные движки памяти через entry point `serafima.memory_engines`, хук `MemoryReranker` и сквозная проверка цитат `citations.py`.
- Потоковый контракт `model.complete.v1` с пушем `text.stream` -> `tray://text-stream`, `ui.settings.schema.v1` + `settings.schema` RPC и `product/settings.py` на `pydantic-settings`.
- Типизированный слой Pydantic v2 (`contracts/schemas.py`) в `platform/sdk` и буферизованный асинхронный writer `TraceStore` в `platform/host`.
- Экспорт структурированных трейсов и метрик из `TraceStore` (JSONL / OTLP JSON) без тел запросов по умолчанию (`scripts/export-traces.py`).
- Кроссплатформенный слой Python (`file_lock.py`, `fs_security.py`) и Rust (`desktop/src/fs_guard.rs`), `Dockerfile` без dev/test-зависимостей, `docker-compose.yml` и CI-матрица 3 ОС (`ubuntu-latest`, `macos-latest`, `windows-latest`).
- Воспроизводимый стенд оценки `evals/` (`engine_bench`, `rag_memory_bench`, `safety_action_gate_bench`, `silence_triage_bench`, `chaos_proxy`), `scripts/run-evals.sh`, 5 ADR (`docs/adr/001..005`), корневой `Makefile`, графы `docs/architecture/{requirements,capabilities}.toml` с 3 фитнес-функциями и документация инженерной культуры (`CONTRIBUTING.md`, `ROADMAP.md`, `CHANGELOG.md`, `docs/experiments/README.md`).

### Изменено
- Переведён `model-openai-compat` на официальный `openai.AsyncOpenAI` SDK (с отклонением дублей `tool_call_id` на wire-уровне и опциональным ключом) и `tools-router` на официальный `mcp` SDK (`stdio` и streamable HTTP с изоляцией `anyio` cancel scope).
- Вынесены доменные промпты критика из `platform/sdk/action_gate.py` в коннекторы `integration-gitlab`, `integration-jira` и `integration-sentry`.
- Ограничена стартовая проверка целостности `assistant` (активные/недоставленные + последние 50 ходов на диалог, `SERAFIMA_ASSISTANT_FULL_VERIFY=1` для полного скана); привязка `process` переведена в `optional_requires`.
- Объединён плагин `procedures` в `company-context` (`resources/skills/` и `knowledge_dir/skills/`).
- Упрощены фабрики плагинов через `optional_requires` (`has_binding(env, alias)`), отвязан demo-транспорт от `product/tests/` (`product/ops/_demo_transport.py`), симлинки в `scripts/` заменены на кроссплатформенные шимы.
- Проверки `mypy`, `flake8`/`pflake8` и `black` в `product/ops/dev-check.sh` переведены на fail-closed; добавлены режимы `--invariants`, `--fast` и `--pkg`.
- Обновлены `README.md`, `ARCHITECTURE.md`, `ROADMAP.md` и `docs/adr/` под итоговое состояние `1.0.0`.

### Удалено
- Около 21.6k LOC мёртвого кода в волне `CLEAN-01` (неиспользуемый FastAPI/DI/CLI web-shell в `platform/host`, 7 мёртвых фабрик, `gitlab rechecks*`, мёртвые модули и стили `desktop/` Rust+Vue, отдельный плагин `plugins/procedures`, сломанные JS-утилиты `firmware/stackchan/`).
- Мёртвые модули, контракты и клиенты прежнего кодинг-воркспейса (`work`/`workspace`/`change_*`, `serafima-desktop`, `serafima-remote`, legacy-фронтенды, `agent_analysis.py`, `repo-investigation`, `build-public-release.sh`).

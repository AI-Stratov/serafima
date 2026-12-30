# ADR-005: Кроссплатформенный tray-клиент, совместимый адаптер модели и MCP

Статус: принято (1.0.0)

## Контекст

На пути к 1.0.0 требовалось убрать привязку к одной ОС (macOS/POSIX) и одному провайдеру модели, сохранить компактный desktop-клиент и поддержать подключение внешних инструментов по открытому протоколу без усложнения ядра.

## Решение

1. **Единый desktop-бинарь `serafima-tray`** (`desktop/`, Tauri 2 + Vue 3 + Rust): удалены старые бинари `serafima-desktop`, `serafima-remote` и legacy-фронтенды. Системный виджет `native-widget` собирается только под macOS (`build.rs`), общие контракты и TLS-pinning вынесены в `crates/serafima-protocol`.
2. **Изоляция POSIX-зависимостей**:
   - Python SDK: `file_lock.py` (`fcntl` / `msvcrt`) и `fs_security.py` (строгие `0o700` / `0o600` / `O_NOFOLLOW` / `dir_fd` на Unix и безопасные проверки без POSIX-вызовов на Windows), платформенные каталоги данных и фолбэк обработчиков сигналов;
   - Host: автономный `lock.py` и фолбэк сигналов без импорта SDK;
   - Rust `desktop/`: единый `src/fs_guard.rs` (`#[cfg(unix)]` / `#[cfg(windows)]`), `libc` перенесён в `[target.'cfg(unix)'.dependencies]`, убран ненужный флаг `macOSPrivateApi`.
3. **Универсальный адаптер модели `plugins/model-openai-compat`**: построен на официальном `openai.AsyncOpenAI` SDK (заменил узкий адаптер `model-glm`). Поддерживает любой OpenAI-совместимый endpoint (OpenAI, OpenRouter, Ollama, vLLM, GLM), опциональный API-ключ для локальных серверов, отклонение дублей `tool_call_id` на wire-уровне, `model.complete.v0`, потоковый `model.complete.v1` (пуш `text.stream` -> `tray://text-stream`) и `/v1/embeddings` через `model.embed.v1`.
4. **MCP-адаптер в `plugins/tools-router/src/serafima_tools_router/mcp_adapter.py`**: построен на официальном `mcp` SDK (`stdio_client` и `streamable_http_client` с изоляцией `anyio` cancel scope в выделенной owner-задаче `asyncio.Task`) и подключает внешние MCP-серверы как обычные инструменты с учётом доступности (`read_deadline`, `instance_unavailable`) и изоляцией сбоев.
5. **Воспроизводимая сборка**: `Dockerfile` (non-root, `python:3.13-slim`), `docker-compose.yml` и матрица CI `ubuntu-latest` / `macos-latest` / `windows-latest` + `hygiene` + `docker`.

## Последствия

- Нет привязки к одному облачному провайдеру или одной ОС в коде.
- Внешние инструменты подключаются через стандартный MCP без написания отдельных плагинов на каждый сервис.
- Локальная машина проверки - macOS; живые GUI-проверки на Windows и Linux вынесены в матрицу CI и явно помечены в отчёте релиза.

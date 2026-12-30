# Serafima

Открытое монорепо личного ассистента Серафима: локальный Host, SDK плагинов, система памяти и контекста, Action Gate, 16 открытых плагинов, desktop-трей (Tauri + Vue) и прошивка Stack-chan.

## Структура репозитория

- `platform/host` - локальный Host (валидация профиля композиции, области отказов, изоляция вызовов и жизненный цикл плагинов).
- `platform/sdk` - контракты (`serafima-plugin-api`) и SDK (`serafima-plugin-sdk`, включая Action Gate, хранилище подключений, SQLite WAL и клиенты памяти).
- `plugins/` - 16 открытых плагинов (`agent-basic`, `assistant`, `bridge-stackchan`, `client-gateway`, `company-context`, `examples/formatter`, `integration-confluence`, `integration-gitlab`, `integration-jira`, `memory-engine-fts`, `memory-ledger`, `model-glm`, `procedures`, `suggestions`, `tools-router`, `ui-catalog`).
- `product/` - композиция профиля `personal_assistant`, продакшн-точка входа `serve_personal_assistant.py`, стартовые знания, ops-скрипты и интеграционные тесты на настоящем Host.
- `desktop/` - клиент в системном трее (macOS/Tauri + Vue) и локальная библиотека `crates/serafima-protocol`.
- `firmware/stackchan/` - прошивка голосового и визуального компаньона Stack-chan (ESP32/PlatformIO).
- `scripts/` - симлинки на основные скрипты разработки, проверки и деплоя.

## Быстрый старт (Python 3.13)

1. Настройте окружение в `product/.venv` и установите пакеты `platform/sdk/packages/plugin-api`, `platform/sdk/packages/plugin-sdk` и плагины из `plugins/` в editable-режиме.
2. Задайте endpoint модели через переменную `SERAFIMA_MODEL_ENDPOINT_URL` (или подключите внешний overlay-модуль через `SERAFIMA_OVERLAY_MODULE`).
3. Запустите полную проверку монорепо:

```bash
bash scripts/dev-check.sh
```

4. Запустите локальное демо:

```bash
product/.venv/bin/python scripts/run-personal-assistant-demo.py --smoke
```

## Подключение внешнего overlay-модуля

Для приватных правил, корпоративных дефолтов и дополнительных плагинов без модификации публичного кода предусмотрена точка расширения:

- `SERAFIMA_OVERLAY_MODULE` (например `my_overlay.overlay`) с опциональными функциями:
  - `get_overlay_defaults() -> Mapping[str, str]` - дефолтные переменные окружения (не перезаписывают явно заданные `os.environ`);
  - `get_overlay_knowledge_dir() -> Path | None` - каталог знаний для безопасного досеивания в `SERAFIMA_KNOWLEDGE_DIR` без перезаписи существующих файлов;
  - `get_overlay_plugins()` возвращает записи `(instance_id, Provider)` или `(instance_id, Provider, bindings)`. В `bindings` имя зависимости плагина связывается с экземпляром профиля. Каждый дополнительный экземпляр запускается в отдельной `failure_area`.

- `SERAFIMA_OVERLAY_DIR` в `scripts/deploy-personal-pi.sh` - синхронизация и установка overlay-пакета и его `knowledge/` на Raspberry Pi.

Чтобы подключение появилось в трее, объявите в пакете представление `cabinet.view` с группой `connections` и рендерером `form.v0`. Установите пакет в окружение хоста, включите его фабрику в профиль и перезапустите хост. При открытии раздела «Настройки → Подключения» трей получит название, поля, запрос чтения и действия из опубликованной формы. [Пример GitLab](plugins/integration-gitlab/src/serafima_gitlab/resources/cabinet.toml) · [Контракт формы](plugins/ui-catalog/src/serafima_ui_catalog/resources/docs/usage/basics.md)

## См. также

- [ARCHITECTURE.md](ARCHITECTURE.md)
- [LICENSE](LICENSE)

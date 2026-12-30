# ADR-001: Локальный Host, изоляция отказов и опциональные зависимости плагинов

Статус: принято (1.0.0)

## Контекст

Серафима объединяет локальный диалоговый контур, память, инструменты и 7 внешних коннекторов (`gitlab`, `jira`, `confluence`, `sentry`, `mail-calendar`, `telegram`, `bridge-stackchan`). Сбой любого внешнего сервиса или отсутствие необязательной связи (например, `embedding_model` или `memory_append`) не должны ронять ядро или плодить комбинации фабрик вида `create_with_a_and_b`.

## Решение

1. Композиция профиля выполняется через `platform/host` (`product/composition/personal_assistant.py`). Каждый внешний коннектор и каждый дополнительный плагин из `SERAFIMA_OVERLAY_MODULE` размещается в отдельной `failure_area`.
2. Зависимости плагинов разделены на обязательные (`requires`) и опциональные (`optional_requires`). Наличие необязательной связи проверяется в рантайме через `has_binding(env, alias)` из `serafima_plugin_sdk.bindings` (`LoadedInstance.optional_requires` в `platform/host/src/backend/domain/runtime/instance.py`).
3. Унифицированные плагины (`tools-router`, `model-openai-compat`) используют одну фабрику с `optional_requires` без комбинаторных вариантов `create_with_*`. Часть legacy-плагинов с несколькими режимами (`integration-gitlab`, `client-gateway`, `assistant`) пока сохраняет отдельные фабрики режимов.
4. Инверсия зависимостей закреплена автотестом `product/tests/test_architecture_invariants.py`. Каталоги `platform/host`, `platform/sdk` и `plugins/client-gateway` не импортируют конкретные интеграции и не объявляют их в `pyproject.toml`.
5. Наблюдаемость построена поверх `TraceStore` (`platform/host/src/backend/infrastructure/runtime/observability.py`). По умолчанию `store_payloads=False`, поэтому тела запросов и промпты не пишутся в трейсы. Доступны экспорт в JSONL, OpenTelemetry JSON и сводка метрик (`scripts/export-traces.py`).

## Последствия

- Сборка профиля стала проще, дублирующие фабрики и ветки конфигурации убраны.
- Приватная накладка подключается через `SERAFIMA_OVERLAY_MODULE` и работает в изолированной `failure_area` без правок публичного репозитория.
- При запуске требуется строгая валидация профиля и явное объявление контрактов и `optional_requires` в каждом плагине.

## Альтернативы

- Монолитное ядро с прямыми импортами коннекторов проще на старте, но сбой одного SDK или необязательного коннектора ломает запуск всего ассистента и мешает чистому подключению overlay.
- Комбинаторные фабрики (`create_with_*_and_*`) при росте числа опциональных связей дают экспоненциальный рост точек входа и тестов.

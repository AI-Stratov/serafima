# Разработка и вклад в Serafima

Короткие правила работы с монорепо `serafima`. Подробная карта модулей - в [ARCHITECTURE.md](ARCHITECTURE.md), решения архитектуры - в `docs/adr/`.

## Быстрые команды (единая точка входа `Makefile`)

```bash
make check-fast                   # гигиена + инварианты + тесты SDK + офлайн evals (< 15 с)
make test-pkg PKG=agent-langgraph # прицельный прогон одного пакета (pytest + mypy + flake8)
make invariants                   # гигиена и архитектурные границы
make eval-offline                 # детерминированный стенд оценки (0 внешних ключей)
make check                        # полный прогон (тесты, Host, demo, evals, линтеры, tray)
pre-commit run --all-files        # хуки форматирования, стиля и публичной гигиены
```

Единственный владелец списков пакетов и проверок - `product/ops/dev-check.sh`. При отсутствии `mypy`, `flake8`/`pflake8` или `black` проверка завершается ошибкой.

## Архитектурные границы

- Направление зависимостей: `platform/` (`plugin-api`, `plugin-sdk`, `host`) -> `plugins/` -> `product/`.
- `platform/` и `plugins/client-gateway` никогда не импортируют конкретные интеграции (`integration-*`, `bridge-stackchan`).
- Новая функциональность добавляется плагином с явными `requires` и `optional_requires` (`has_binding(env, alias)`), а не веткой внутри `Host`.
- Внешние побочные эффекты (запись в GitLab, Jira и др.) проходят через `ActionGate` (`preview_token` + `content_hash` + атомарная идемпотентность до внешнего POST).
- Ошибки внешних источников изолируются в собственных `failure_areas`.

## Как добавить новый плагин

1. Скопируйте минимальный шаблон `plugins/examples/formatter`.
2. Объявите `pyproject.toml`, `api_version = "0.1"`, `plugin_id`, `requires` / `optional_requires` и фабрику `create(config, env)`.
3. Зарегистрируйте плагин в `product/ops/dev-check.sh`, `.github/workflows/ci.yml`, `Dockerfile`, `product/ops/deploy-personal-pi.sh` и `docs/architecture/capabilities.toml`. Полноту покрытия проверяет `product/tests/test_architecture_invariants.py`.
4. При необходимости подключите плагин в `product/composition/personal_assistant.py` или через внешний `SERAFIMA_OVERLAY_MODULE`.

## Гигиена кода и коммитов

- Без секретов, токенов, приватных ключей и корпоративных доменов (`product/ops/check-public-hygiene.py` сканирует файлы и историю git).
- Используйте обычные дефисы (`-`), без длинных тире, и переводы строк LF.
- Перед коммитом обязательны `make check-fast` (либо `make test-pkg` по затронутым пакетам), `make check` на финальной ревизии и `pre-commit run --all-files`.

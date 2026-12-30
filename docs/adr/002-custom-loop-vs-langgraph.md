# ADR-002: Два движка агента - собственный цикл vs LangGraph (и сравнение с PydanticAI)

Статус: принято (1.0.0)

## Контекст

Движку агента нужны две разные эксплуатационные характеристики:
1. Минимальный расход памяти и быстрый холодный старт для простых read-only диалогов и компактных хостов (включая Raspberry Pi).
2. Возобновляемое состояние в SQLite, пауза перед чувствительным инструментом (HITL `interrupt` / `Command(resume=...)`) и явная топология графа для сложных многошаговых сценариев.

## Решение

Оба движка изолированы за единым контрактом `agent.execute.v1` и переключаются переменной `SERAFIMA_AGENT_ENGINE=langgraph|basic`:
- `plugins/agent-langgraph` (дефолт в проде) - `StateGraph` с `AsyncSqliteSaver` (`checkpoints.sqlite3`), узлами `prepare_context -> call_model -> budget_guard -> hitl_gate -> execute_tools -> call_model / finalize`, проверкой лимитов, UI-пакетом `plugins/agent-langgraph/src/serafima_agent_langgraph/resources/contributions.toml` (запросы `graph`, `checkpoints` и команда `resume` с `CommandReceiptStore`) и экспортом графа `agent.graph.mermaid.v1`. В прод-чате `assistant` пока вызывает только `agent.execute.v1` (`interrupt_before_tools=[]`), поэтому HITL `interrupt`/`resume` и UI-запросы проверены в тестах и `evals/engine_bench.py`, а подключение к `serafima-tray` запланировано.
- `plugins/agent-basic` (облегчённый fallback) - лёгкий цикл без сторонних агентных фреймворков.

## Замеры `evals/engine_bench.py` (macOS, Python 3.13, изолированный импорт)

| Движок | pass_rate | avg_steps | p50 (ms) | p95 (ms) | cold_start (ms) | RSS (MB) | HITL checkpoint/resume |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `agent-basic` | 1.00 | 1.67 | 0.093 | 0.143 | 76.98 | 31.23 | нет |
| `agent-langgraph` | 1.00 | 1.67 | 8.413 | 8.616 | 367.7 | 80.95 | да (в `engine_bench` / тестах) |

Холодный старт и RSS сняты в отдельных дочерних процессах при импорте `serafima_agent_basic.plugin` и `serafima_agent_langgraph.plugin`. `agent-langgraph` добавляет около 50 MB RSS и 291 ms холодного старта ради встроенного checkpointer и контрактов HITL.

## Сравнение с PydanticAI

| Критерий | `agent-basic` | `agent-langgraph` | PydanticAI |
| --- | --- | --- | --- |
| Холодный старт и RSS | минимальные (56.02 ms, 29.92 MB) | выше (317.89 ms, 81.33 MB) | средние, типизация через Pydantic |
| Строгие typed-выходы и DI | через контракты `serafima-plugin-sdk` | через контракты `serafima-plugin-sdk` | встроенная типизация и DI |
| Долгоживущие checkpoint/resume в SQLite | нет | да (`AsyncSqliteSaver`) | нет встроенного checkpointer уровня графа |
| Явная топология и Mermaid-экспорт | линейный цикл | да (`agent.graph.mermaid.v1`) | цикл агента без графа состояний |
| Зависимость ядра от фреймворка | нулевая | изолирована в одном плагине | привязка к модели зависимостей фреймворка |

PydanticAI удобен там, где основная задача - типизированный ответ и Python DI внутри сервиса. В Серафиме валидация, DI и таймауты уже заданы на уровне `Host` и `serafima-plugin-sdk` (включая `contracts/schemas.py`). В проде по умолчанию используется `agent-langgraph` ради checkpointer, HITL `interrupt` и наблюдаемого графа, а `agent-basic` оставлен как лёгкий fallback для компактных установок.

## Последствия

- Плагины и шлюз `client-gateway` не зависят от выбора движка.
- При необходимости третий движок (включая адаптер к PydanticAI) добавляется как ещё один плагин за `agent.execute.v1` без правки остального кода.

# ADR-004: Событийная гибридная память (Ledger + RRF) и проверка цитат

Статус: принято (1.0.0)

## Контекст

Инженерная память должна одновременно:
1. Хранить факты аудируемо, без утечки секретов и без петли обратной связи (повторной записи собственных воспоминаний).
2. Находить как точные идентификаторы (`APP-101`, `SENTRY-77`), так и перефразированные RU/EN запросы.
3. Позволять полностью перестроить поисковый индекс из исходного журнала и отсеивать неподтверждённые URL-ссылки в ответах ассистента.

## Решение

1. Источник истины - append-only журнал `plugins/memory-ledger`. На границе записи (`MemoryLedgerService.append`) срабатывает Ingestion Gate (`sanitize.py` поверх канонических SDK-хелперов `strip_invisible_unicode` / `contains_recall_tag` / `sanitize_memory_text`): вырезка невидимых bidi/control символов, маскирование секретов (`PEM`, `Bearer`/`Basic`, токены, `key=value`), защита от петли по `recall_tag` и извлечение сущностей.
2. Поисковая проекция `plugins/memory-engine-fts` (подключаемая через entry point `serafima.memory_engines` = `"fts"` с хуком `MemoryReranker`) пересобирается из журнала (`reset_projection` + `apply_batch`) и поддерживает режимы `embedding_mode="off"|"local"`:
   - `off`: SQLite FTS5 (BM25 + RU/EN стоп-слова) + сопоставление сущностей;
   - `local`: 3-канальное RRF-слияние (BM25 + сущности + 256-мерные RU/EN word + 3/4-char subword n-gram векторы, порог `MIN_VECTOR_SIMILARITY = 0.25`);
   - `remote`: зарезервировано для `MEM-2.0`; в `1.0.0` явно бросает `NotImplementedError`.
3. Сквозная проверка обоснованности (`platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/citations.py`) встроена в `assistant`: сейчас она вырезает неподтверждённые URL (`strip_ungrounded_urls=True`); проверка не-URL идентификаторов, чисел и дат отложена до RU/EN NLI-зонда в `MEM-2.0`.

## Замеры `evals/rag_memory_bench.py` (`0 LLM`, 10 записей / 8 запросов)

| Режим | Recall@5 | MRR | Abstention | Citations | Secret Redaction | Replay | p95 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `FTS5-only` (`off`) | 0.67 | 0.67 | 1.00 | 1.00 | 1.00 | 1.00 | 0.313 |
| `Hybrid RRF` (`local`) | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.495 |

Синхронно с `docs/experiments/README.md`: после добавления RU/EN стоп-слов (`HARDEN-01`, включая `"на"`) `abstention` вырос до `1.00`. `LocalSemanticEmbedder` является детерминированным hashed n-gram проектором (не нейросетевой моделью) и не закрывает сложные перефразы (`nolima_paraphrase_recall = 0.5` на 10K срезе).

## Последствия

- Нет отдельной векторной БД в базовой поставке: всё работает локально в SQLite WAL с детерминированным `replay`.
- Переход на нейросетевые эмбеддинги и реранкер выполняется заменой слоя 2 через entry point `serafima.memory_engines` и хук `MemoryReranker` без смены схемы журнала `memory-ledger`.

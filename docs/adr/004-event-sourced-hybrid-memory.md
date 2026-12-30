# ADR-004: Событийная гибридная память (Ledger + RRF) и проверка цитат

Статус: принято (1.0.0)

## Контекст

Инженерная память должна одновременно:
1. Хранить факты аудируемо, без утечки секретов и без петли обратной связи (повторной записи собственных воспоминаний).
2. Находить как точные идентификаторы (`APP-101`, `SENTRY-77`), так и перефразированные RU/EN запросы.
3. Позволять полностью перестроить поисковый индекс из исходного журнала и отсеивать неподтверждённые URL-ссылки в ответах ассистента.

## Решение

1. Источник истины - append-only журнал `plugins/memory-ledger`. На границе записи (`MemoryLedgerService.append`) срабатывает Ingestion Gate (`sanitize.py` поверх SDK-хелперов `strip_invisible_unicode`, `MEMORY_RECALL_TAG_PREFIX` и `sanitize_memory_text`): удаление невидимых bidi/control символов, маскирование секретов (`PEM`, `Bearer`/`Basic`, токены, `key=value`), защита от петли по `recall_tag` и извлечение сущностей.
2. Поисковая проекция `plugins/memory-engine-fts` (подключаемая через entry point `serafima.memory_engines` = `"fts"` с программным хуком `MemoryReranker`, пока не выведенным в конфиг плагина) пересобирается из журнала (`reset_projection` + `apply_batch`) и поддерживает режимы `embedding_mode="off"|"local"`:
   - `off` использует SQLite FTS5 (BM25 + RU/EN стоп-слова) и сопоставление сущностей.
   - `local` использует 3-канальное RRF-слияние (BM25, сущности и 256-мерные RU/EN word + 3/4-char subword n-gram векторы, порог `MIN_VECTOR_SIMILARITY = 0.25`).
   - `remote` явно бросает `NotImplementedError`, пока не подключён удалённый эмбеддер.
3. Проверка обоснованности (`platform/sdk/packages/plugin-sdk/src/serafima_plugin_sdk/citations.py`) встроена в `assistant`. Функция `verify_groundedness` сравнивает URL-ссылки ответа с допустимыми источниками и при `strip_ungrounded_urls=True` вырезает неподтверждённые адреса. Проверка не-URL фактов и дат планируется отдельным NLI-этапом.

## Замеры `evals/rag_memory_bench.py` (10 записей / 8 запросов)

| Режим | Recall@5 | MRR | Abstention | Citations | Secret Redaction | Replay | p95 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `FTS5-only` (`off`) | 0.67 | 0.67 | 1.00 | 1.00 | 1.00 | 1.00 | 0.37 |
| `Hybrid RRF` (`local`) | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.565 |

`LocalSemanticEmbedder` является детерминированным hashed n-gram проектором (не нейросетевой моделью), поэтому на диагностике перефразировок без общих ключевых слов его качество ограничено (`evals/memory_baseline.py`, `nolima_paraphrase_recall = 0.5` на 200-записном срезе).

## Последствия

- В базовой поставке нет отдельной векторной БД, всё работает локально в SQLite WAL с детерминированным `replay`.
- Переход на нейросетевые эмбеддинги и реранкер выполняется заменой слоя 2 через entry point `serafima.memory_engines` и хук `MemoryReranker` без смены схемы журнала `memory-ledger`.

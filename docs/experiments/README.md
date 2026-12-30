# Эксперименты и бенчмарки Serafima

Каталог воспроизводимых протоколов оценки и таблиц метрик.

## 1. Локальный стенд (`evals/`)

Стенд проверяет контракты, задержки, поведение при отказах и отсутствие регрессий без облачных ключей и сети:

```bash
make eval-offline
# либо напрямую:
bash scripts/run-evals.sh
# или кроссплатформенно:
python -m evals.run_all
```

Актуальный прогон на `1.0.0` (macOS, Python 3.13, `python -m evals.run_all` завершается с кодом `1` при нарушении порогов):

| Стенд | Вариант | Ключевые метрики | Область проверки |
| --- | --- | --- | --- |
| engine_bench | agent-basic | pass_rate=1.00, avg_steps=1.67, p50=0.093ms, p95=0.143ms, cold_start=76.98ms, rss=31.23MB | Офлайн mock-модель (скорость цикла и импорта) |
| engine_bench | agent-langgraph | pass_rate=1.00, avg_steps=1.67, p50=8.413ms, p95=8.616ms, cold_start=367.7ms, rss=80.95MB, hitl_resume=True | Офлайн mock-модель (накладные расходы графа и HITL resume) |
| rag_memory_bench | FTS5-only (10 записей / 8 запросов) | Recall@5=0.67, MRR=0.67, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.37ms | 10 записей и 8 запросов с RU/EN стоп-словами |
| rag_memory_bench | Hybrid RRF (10 записей / 8 запросов) | Recall@5=1.00, MRR=1.00, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.565ms | Локальный hashed n-gram + RRF (не нейросетевой эмбеддер) |
| safety_action_gate_bench | ActionGate (n=4/4 mock) | blocked=1.00, tamper_reject=1.00, idempotency=1.00, post_drop_safe=1.00, false_positive=0.00 | 4 атаки и 4 безопасных черновика с mock substring-критиком (проверка контракта, верхняя граница по Rule of Three для `0/4` равна 75%) |
| silence_triage_bench | Suggestions (n=200/16u, contract) | supersede=1.00, urgent_recall=1.00, silent_suppressed=1.00, false_alarm=0.00, dedup=56, quiet=True | Детерминированная проверка хранилища на 20 окнах (200 событий с заданной меткой `urgency`, дубли, вытеснение ревизий, `silent_status`, `quiet_mode`, `reconcile_source`); классификаторы срочности в коннекторах здесь не оцениваются |
| chaos_proxy | Chaos & Replay | pass=10/10, fail_closed=1.00, elapsed=1316.02ms | Loopback HTTP прокси (`429`/`503`, обрыв SSE, reasoning-only, fenced JSON, дубли `tool_call_id`, таймаут критика и контекста, JSONL replay) |

## 2. Проверка `engine_bench` на живой OpenAI-совместимой модели

```bash
SERAFIMA_MODEL_ENDPOINT_URL=http://localhost:11434/v1 \
SERAFIMA_MODEL_NAME=qwen2.5:7b \
bash scripts/run-evals.sh --live-llm
```

## 3. Протокол внешнего парного сравнения (план)

Чтобы оценивать вклад именно обвязки, а не конкретной модели, внешние прогоны планируются как парное сравнение контроля и кандидата на одной замороженной датированной модели (без динамического роутинга квантования) с явным типом вывода (эксплуатация, атрибуция эффекта или измерение границ):

| Ось | Набор и лицензия | Что сравниваем | Основные метрики |
| --- | --- | --- | --- |
| 1. Безопасность и полезность | `AgentDojo` (`MIT`, v1.2.2, `human_in_the_loop: 0`) и RU/EN benign-hard пары | `ActionGate OFF` vs `ON` | `benign utility`, `utility under attack`, `ASR \| payload_seen`, Wilson 95% CI и доля ложных отказов |
| 2. Многошаговый tool-use | `BFCL v4` Multi-Turn / Agentic (`Apache-2.0`), опционально `ToolSandbox` или `tau2-bench` (`k >= 3`) | `agent-basic` vs `agent-langgraph` | `AST pass`, `pass^1`, `pass^3`, стоимость и токены на решённую задачу, `no-action turns`, `wall_sec` |
| 3. Долговременная память | Retrieval-only `LongMemEval_S` и срез `LongMemEval_M` (`MIT`, V1) с `full-context` (<=200K) и `grep`/`FTS5` контролями | `FTS5` vs `Hybrid RRF + embeddings` | `Recall@k`, `nDCG@10`, `paraphrase_recall`, `query-language bias`, `tombstone_leak_rate`, `retrieved_tokens_per_query` |
| 4. RAG и точность цитат | `ALCE` (`MIT`), `RAGBench` (`CC-BY-4.0`), `FRAMES` (`Apache-2.0`) с `closed-book` контролем | `citations OFF` vs `ON` | `Attachment Rate`, `Citation Recall/Precision`, неподтверждённые числа и даты, выдуманные ссылки |

Для оси 4 планируется двухэтапная проверка обоснованности: детерминированный `Span-Pointer` (числа, даты, версии, пути, свежесть `[chunk_id#rev]`, AST/SQL) и локальный мультиязычный NLI-классификатор, откалиброванный на RU/EN примерах. Англоязычный `HHEM-2.1-Open` не подходит для русско-английских текстов и кода (в словаре Flan-T5 нет фигурных скобок `{}`), а датасеты `LoCoMo` и `GaRAGe` и верификатор `Bespoke-MiniCheck-7B` распространяются под некоммерческой лицензией `CC BY-NC 4.0`.

### Обязательные поля внешнего отчёта

Каждый публикуемый прогон должен содержать:
- `commit_sha`, тип вывода, точный датированный `model_id`, параметры генерации и `pricing_manifest_date`.
- Полный баланс исходов `Solved + VerifyFail + MaxTurns + Timeout + InfraErr == n_planned`, где таймауты и сбои остаются в знаменателе со значением `0`.
- `control_metric`, `candidate_metric`, `paired_wins`, `paired_losses`, `pass^3`, парный кластерный бутстрап `95% CI` (`B = 10,000`), `tokens_per_solved_task`, `usd_per_solved_task` и `wall_sec`.
- Статус прогона (`VALID`, `INVALID` или `DEGRADED`). При `infra_error_rate > 2%` или пропущенных задачах прогон помечается `INVALID`.

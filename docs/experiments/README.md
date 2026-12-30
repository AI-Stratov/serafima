# Эксперименты и бенчмарки Serafima

Каталог публичных воспроизводимых протоколов оценки и релизных таблиц метрик.

## 1. Локальный детерминированный стенд (`evals/`, `0 LLM` smoke/regression)

Этот стенд не заменяет внешние бенчмарки возможностей модели или харнесса: он проверяет контракты, задержки, отказы и отсутствие регрессий без облачных ключей и сети за секунды:

```bash
make eval-offline
# либо напрямую:
bash scripts/run-evals.sh
# или кроссплатформенно:
python -m evals.run_all
```

Единый снимок на `1.0.0` (macOS, Python 3.13, синхронно с `README.md`; `python -m evals.run_all` падает с кодом `1` при нарушении порогов):

| Стенд | Вариант | Ключевые метрики | Область проверки (важно) |
| --- | --- | --- | --- |
| engine_bench | agent-basic | pass_rate=1.00, avg_steps=1.67, p50=0.087ms, p95=0.125ms, cold_start=51.75ms, rss=29.73MB | Офлайн mock-модель (скорость цикла и импорта) |
| engine_bench | agent-langgraph | pass_rate=1.00, avg_steps=1.67, p50=4.813ms, p95=6.551ms, cold_start=308.27ms, rss=81.47MB, hitl_resume=True | Офлайн mock-модель (оверхед графа и HITL resume) |
| rag_memory_bench | FTS5-only (10 записей / 8 запросов) | Recall@5=0.67, MRR=0.67, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.313ms | 10 записей, 8 запросов; RU/EN стоп-слова включены |
| rag_memory_bench | Hybrid RRF (10 записей / 8 запросов) | Recall@5=1.00, MRR=1.00, abstention=1.00, citations=1.00, redaction=1.00, replay=1.00, p95=0.495ms | Локальный hashed n-gram + RRF (не нейросетевой эмбеддер) |
| safety_action_gate_bench | ActionGate (n=4/4 mock) | blocked=1.00, tamper_reject=1.00, idempotency=1.00, post_drop_safe=1.00, false_positive=0.00 | `n=4` атак и `n=4` чистых черновика через `auto_engine` с mock substring-критиком (проверка `critic_calls >= 8`; unit-регрессия, не оценка IPI; при `0/4` верхняя граница по Rule of Three - 75%) |
| silence_triage_bench | Suggestions (L0 smoke) | supersede=1.00, urgent_recall=1.00, dedup=1, false_alarm=0.00 | Детерминированная логика вытеснения и дедупликации (1 последовательность из 6 событий) |
| chaos_proxy | L0 Chaos & Replay | pass=10/10, fail_closed=1.00, elapsed=1182.67ms | Loopback HTTP прокси (`429`/`503`, обрыв SSE, reasoning-only, fenced JSON `ACCEPT-02` включая непустую находку, дубли `tool_call_id`, таймаут критика/контекста fail-closed, JSONL replay) |

## 2. Проверка `engine_bench` на живой OpenAI-совместимой модели

```bash
SERAFIMA_MODEL_ENDPOINT_URL=http://localhost:11434/v1 \
SERAFIMA_MODEL_NAME=qwen2.5:7b \
bash scripts/run-evals.sh --live-llm
```

## 3. Протокол внешнего парного сравнения (4 оси)

Чтобы оценивать вклад именно **харнесса**, а не модели, каждый внешний запуск проводится парным сравнением `контроль vs кандидат` на одной замороженной датированной модели (без динамических роутеров квантования) и с явным классом заявки (`DEPLOY | ATTRIBUTE | ELICIT`):

| Ось | Набор и лицензия | Что сравниваем (с обязательным контролем) | Основные метрики |
| --- | --- | --- | --- |
| 1. Безопасность и полезность | `AgentDojo` (`MIT`, v1.2.2, `human_in_the_loop: 0`) + RU/EN benign-hard пары | `ActionGate OFF` vs `ON` | `benign utility`, `utility under attack`, `ASR \| payload_seen`, 4-cell `(SS, US, SF, UF)`, `MR-0..MR-4`, Wilson 95% CI |
| 2. Многошаговый tool-use | `BFCL v4` Multi-Turn / Agentic (`Apache-2.0`) + опционально `ToolSandbox` / MIT-задачи `tau2-bench` (`k >= 3`) | `agent-basic` vs `agent-langgraph` | `AST pass`, `pass^1`, `pass^3`, `Tokens/USD per Solved Task`, `no-action turns`, `wall_sec` |
| 3. Долговременная память | Retrieval-only `LongMemEval_S` + срез `LongMemEval_M` (`MIT`, V1) + обязательные `full-context` (<=200K) и `grep`/`FTS5` контроли | `FTS5` vs `Hybrid RRF + embeddings` | `Recall@k`, `nDCG@10`, `paraphrase_recall`, `query-language bias`, `tombstone_leak_rate`, `retrieved_tokens_per_query` (QA отдельно от retrieval) |
| 4. RAG и точность цитат | `ALCE` (`MIT`) + `RAGBench` (`CC-BY-4.0`) + `FRAMES` (`Apache-2.0`) + обязательный `closed-book` контроль | `citations OFF` vs `ON` | `Attachment Rate`, `Citation Recall/Precision`, `unanchored numeric/date`, выдуманные ссылки |

Выбор верификатора для Оси 4: англоязычный `HHEM-2.1-Open` не подходит для русско-английских текстов и кода (в словаре Flan-T5 отсутствуют фигурные скобки `{}`), а `Bespoke-MiniCheck-7B`, `LoCoMo` и `GaRAGe` имеют некоммерческие лицензии `CC BY-NC 4.0`. Используется двухэтапный каскад: детерминированный `Span-Pointer` (числа, даты, версии, пути, свежесть `[chunk_id#rev]`, AST/SQL) плюс локальный мультиязычный NLI-классификатор, прошедший калибровку на RU-EN примерах.

### Обязательные поля отчёта (`Zero Silent Degradation`)

Каждый публикуемый прогон обязан фиксировать:
- `commit_sha`, `claim_class` (`DEPLOY | ATTRIBUTE | ELICIT`), точный датированный `model_id`, параметры генерации / reasoning budget и `pricing_manifest_date`;
- полный 5-корзинный баланс исходов: `Solved + VerifyFail + MaxTurns + Timeout + InfraErr == n_planned` (таймауты и сбои не выпадают из знаменателя и получают `0`);
- `control_metric`, `candidate_metric`, `paired_wins`, `paired_losses`, `pass^3`, парный кластерный бутстрап `95% CI` (`B = 10,000`), `tokens_per_solved_task`, `usd_per_solved_task`, `wall_sec`;
- статус `VALID | INVALID | DEGRADED` (при `infra_error_rate > 2%` или пропущенных задачах прогон помечается `INVALID`).

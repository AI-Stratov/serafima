# Подключение OpenAI-совместимой модели

Плагин `serafima-model-openai-compat` исполняет `model.complete.v0` (SSE и обычный JSON)
и `model.embed.v1` (`/embeddings`) для любого OpenAI-совместимого сервиса:
OpenAI, OpenRouter, Ollama, vLLM, LM Studio, GLM и локальных шлюзов.

## Настройка

Обязательные поля профиля:

- `endpoint_url` - базовый HTTP(S) URL (`.../v1`) или полный URL `.../chat/completions`;
- `model_alias` - имя модели, до 128 символов;
- `ca_file` - null или абсолютный путь к CA-файлу (TLS-проверка включена);
- таймауты и лимиты: `connect_timeout_seconds`, `read_idle_timeout_seconds`,
  `request_deadline_seconds`, `max_concurrent_requests`, `max_request_bytes`,
  `max_response_bytes`.

Необязательные поля:

- `credential_env` - имя переменной окружения с Bearer-токеном или `null` для
  локальных серверов без ключа (например Ollama и vLLM);
- `embeddings_url` - явный HTTP(S) URL endpoint'а embeddings (по умолчанию
  вычисляется рядом с `endpoint_url` как `.../embeddings`);
- `embedding_model` - имя модели эмбеддингов (по умолчанию совпадает с `model_alias`).

Токен читается только из переменной окружения, указанной в `credential_env`.
Файлы `.env`, связка ключей и автопоиск токена не используются. Значение не
попадает в конфиг, trace и сообщения об ошибках.

## Ограничения

- Один HTTP attempt на вызов модели: retry и fallback выполняет вызывающий шаг.
- `open()` не обращается к модели: готовность плагина не доказывает доступность backend.
- Proxy-настройки окружения не читаются автоматически.

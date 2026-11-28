# Подключение модели GLM

Плагин `serafima-model-glm` исполняет `model.complete.v0` через один HTTP
запрос к chat/completions и возвращает собранный ответ. История и исполнение
инструментов остаются в агенте.

## Настройка

Конфиг задаётся в профиле. Все поля обязательны:

- `endpoint_url` - полный HTTP(S) URL chat/completions, суффикс не добавляется;
- `model_alias` - псевдоним модели, до 128 символов;
- `credential_env` - имя переменной окружения с Bearer token;
- `ca_file` - null или абсолютный путь к CA-файлу (TLS-проверка включена);
- таймауты и лимиты: `connect_timeout_seconds`, `read_idle_timeout_seconds`,
  `request_deadline_seconds`, `max_concurrent_requests`, `max_request_bytes`,
  `max_response_bytes`.

Токен читается только из переменной окружения, названной в `credential_env`.
Файлы `.env`, keychain и автопоиск токена не используются. Значение не
попадает в конфиг, trace и ошибки. Пустое значение, пробелы по краям или
перевод строки внутри считаются ошибкой конфигурации. Замена токена требует
перезапуска instance.

Пример:

```
export SERAFIMA_GLM_TOKEN="..."
```

и в профиле `credential_env = "SERAFIMA_GLM_TOKEN"`.

## Ограничения

- Один HTTP attempt на model call: retry, fallback и второй запрос не выполняются,
  решение о повторе принимает вызвавший шаг.
- Open не обращается к модели: готовность adapter не доказывает доступность backend.
- Proxy-настройки окружения не читаются; при необходимости proxy нужен явный
  конфиг отдельным пакетом.
- Reasoning, temperature, seed, cache и stream_options не посылаются, действуют
  настройки сервера.

## Известные ошибки

- `model_request_too_large` - запрос превысил `max_request_bytes` до отправки;
- `model_response_too_large` - ответ или событие превысили лимит байт;
- `model_stream_interrupted` - поток оборван или не содержит finish_reason и [DONE];
- `model_protocol_error` - провайдер ответил вне согласованного формата;
- `model_provider_error` - провайдер сообщил об ошибке внутри потока;
- `model_auth_failed`, `model_unavailable`, `model_timeout`, `model_rate_limited`,
  `model_request_rejected`, `model_deadline`, `model_transport_error`,
  `model_http_error` - ошибки транспорта и доступа с фиксированным описанием
  без тела ответа.

# Плагин Серафимы serafima.client-gateway

Плагин публикует TLS WebSocket вход в ассистента на IPv4-адресе из конфига. Клиент
подключается с bearer-токеном по протоколу `serafima.text.v1` или UI-протоколу
`serafima.ui.v1`, видит настроенные разговоры и отправляет реплики.

Публикуемые контракты:

- `text.dispatch.v0` - submit/get/cancel/history по настроенным разговорам.
- `text.gateway.status.v0` - состояние транспорта (server_id, listening, порт).
- `delivery.offer.v0` / `delivery.lookup.v0` - durable receipts доставки.
- `gateway.ui.push.v1` - доставка событий `suggestions.feed` и `text.stream` в UI-сессии.

Классы `UiTextGatewayPlugin` и `PersonalAssistantGatewayPlugin` объединяют текстовый
канал, RPC каталога и схемы настроек (`settings.schema`), подписку на события UI и
защищённые операции с учётными данными (`credential.v2`, плюс совместимость с
`gitlab.credentials.v1`).

Плагин требует `assistant.conversation.ensure.v1`, `assistant.submit.v1`,
`assistant.cancel.v1`, `assistant.get.v2` и `assistant.history.v2`.
Bearer-токен и пути TLS-файлов читаются из env при open и не попадают в
логи и payload.

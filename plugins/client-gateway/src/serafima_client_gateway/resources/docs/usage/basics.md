# Плагин Серафимы serafima.client-gateway: текстовый WebSocket-транспорт text.v1

Плагин публикует текстовый вход в ассистента: TLS WebSocket на IPv4-адресе из конфига с
протоколом `serafima.text.v1`. Клиент подключается с bearer-токеном, видит
настроенные разговоры и отправляет короткие реплики.

Публикуемые контракты:

- `text.dispatch.v0` - submit/get/cancel/history по настроенным разговорам;
- `text.gateway.status.v0` - состояние транспорта (server_id, listening, порт);
- `delivery.offer.v0` / `delivery.lookup.v0` - durable receipts доставки.

Плагин требует `assistant.conversation.ensure.v1`, `assistant.submit.v1`,
`assistant.cancel.v1`, `assistant.get.v2` и `assistant.history.v2`.
Bearer-токен и пути TLS-файлов читаются из env при open и не попадают в
логи и payload.

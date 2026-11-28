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
История сохраняет различие между вводом пользователя и результатом работы.
У `work_result` поле `accepted_result_ref` содержит канонический JSON объекта
AcceptedResultRef в UTF-8: ключи отсортированы, пробелов и внешней обёртки нет.
Bearer-токен и пути TLS-файлов читаются из env при open и не попадают в
логи и payload.

Для профиля с терминальными исходами работы используются фабрики
`create_outcomes` или `create_ui_text_outcomes`. Они требуют
`assistant.get.v3`/`assistant.history.v3`, публикуют `text.dispatch.v1` и
выбирают `serafima.text.v2` на `/text/v2/ws`. UI handshake сохраняет
`serafima.ui.v1` и явно объявляет feature `text.v2`. Native-конфиг такого
профиля содержит `"text_protocol":"serafima.text.v2"`; несовпадение версии
не включает другой протокол автоматически.

В text.v2 источник `programmatic` содержит `event_id`, непрозрачный строковый
`source_ref`, `event_kind` и JSON-объект `payload`. Gateway проверяет typed
Assistant trigger и проецирует result/failure в этот конверт. Transport не
исполняет payload и не открывает source_ref. Payload ограничен глубиной 16,
4096 JSON-значениями и суммой 65536 UTF-8 байт строковых значений и ключей.
Полные frame limits действуют отдельно. Submit/cancel и их input ID не меняются.
Старые фабрики сохраняют v1/v2 Assistant reader и не представляют failure как
accepted result.

Для Workspace профиль выбирает `create_ui_text_workspace` или
`create_ui_text_workspace_cabinet` и связывает `workspace_directory` с
`workspace.conversations.v1`. Дополнительные поля конфига не нужны.
Список разговоров приходит только из Workspace. Существующий ID проекта,
задачи или разговора сам по себе не разрешает чтение и отправку реплик.
Архивное обсуждение остаётся доступным для прежних результатов и доставок.

UI handshake объявляет `text.directory.v1`. Вызов `text.directory` с пустым
объектом обновляет список; ответ содержит `provider_instance_id`,
`resource_revision` и прежний текстовый `hello`. Native-клиент использует
`ui_text_directory_refresh` без параметров и проверяет сервер и ассистента
перед обновлением своего списка. Клиент без этой возможности может продолжить
прежний разговор; Workspace попросит обновить клиент перед созданием нового.

При отключении Workspace профиль выбирает `create_ui_text_identity` или
`create_ui_text_identity_cabinet`. Конфиг остаётся прежним, связь с Workspace
не нужна. Эти фабрики подтверждают ассистента и явно настроенные разговоры
через тот же `text.directory.v1`. Поэтому клиент с уже сохранённой привязкой
продолжает обычный разговор с прежним ассистентом. Остальные обсуждения не
переназначаются на основной разговор. Их история и принятые receipts сохраняются,
а доступ к ним возвращается при подключении соответствующего каталога.

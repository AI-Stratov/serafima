# serafima.ui-catalog

Плагин отдаёт каталог UI для настроенного набора экземпляров: проекцию
composition (declarations, k_catalog, ui_queries, help_targets) и
producer-хеши command definitions. Хеши считаются один раз при сборке
каталога; потребители используют их как непрозрачные токены.

Сервисы:

- `ui.catalog.read.v1` - полный каталог scope: {} без server_id.
- `ui.catalog.query.v1` - envelope query routed к writer экземпляра.
- `ui.catalog.command.v1` - envelope command с проверкой producer-хеша.
- `ui.catalog.docs_read.v1` - текст секции справки из UI scope.

## Scope

В config плагина задаётся `instance_ids`. Экземпляры вне scope не попадают
в проекцию и не влияют на `ui_catalog_revision`: она считается до всякой
выдачи и не зависит от того, какой экземпляр запрошен. Query и command
на экземпляр вне scope отвечают unavailable до обращения к writer;
`docs_read` выдаёт `instance_ids` только как пересечение справки со scope.

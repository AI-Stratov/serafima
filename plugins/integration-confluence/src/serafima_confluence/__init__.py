"""Read-only Confluence integration plugin for Serafima."""

__all__ = ["create", "create_assistant"]


def __getattr__(name: str):
    if name in ("create", "create_assistant"):
        from serafima_confluence import plugin

        return getattr(plugin, name)
    raise AttributeError(name)

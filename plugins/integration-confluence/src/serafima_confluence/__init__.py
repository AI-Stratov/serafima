"""Read-only Confluence integration plugin for Serafima."""

__all__ = ["create"]


def __getattr__(name: str):
    if name == "create":
        from serafima_confluence import plugin

        return getattr(plugin, name)
    raise AttributeError(name)

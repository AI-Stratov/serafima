from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .di import Container, container_resources, init_container

__all__ = ["Container", "container_resources", "init_container"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import di

        return getattr(di, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

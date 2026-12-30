"""Optional plugin binding inspection helper."""

from __future__ import annotations


def has_binding(env: object, alias: str) -> bool:
    checker = getattr(env, "has_binding", None)
    if callable(checker):
        return bool(checker(alias))
    return False

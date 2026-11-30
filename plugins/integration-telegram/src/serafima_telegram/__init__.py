"""Strict read-only Telegram userbot integration plugin for Serafima."""

from __future__ import annotations

from serafima_telegram.plugin import (
    TelegramPlugin,
    create,
    create_assistant,
    create_assistant_with_memory,
)

__all__ = [
    "TelegramPlugin",
    "create",
    "create_assistant",
    "create_assistant_with_memory",
]

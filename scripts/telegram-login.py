#!/usr/bin/env python3
"""Create a dedicated read-only Telegram userbot session for Serafima."""

from __future__ import annotations

import sys
from pathlib import Path

TELEGRAM_SRC = (
    Path(__file__).resolve().parents[1] / "plugins" / "integration-telegram" / "src"
)
if str(TELEGRAM_SRC) not in sys.path:
    sys.path.insert(0, str(TELEGRAM_SRC))

from serafima_telegram.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())

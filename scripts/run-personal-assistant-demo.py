"""Thin cross-platform shim delegating to product/ops/run-personal-assistant-demo.py."""

from __future__ import annotations

import runpy
from pathlib import Path

if __name__ == "__main__":
    target = (
        Path(__file__).resolve().parents[1]
        / "product"
        / "ops"
        / "run-personal-assistant-demo.py"
    )
    runpy.run_path(str(target), run_name="__main__")

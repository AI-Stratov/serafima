"""Deterministic Engine A (SQLite WAL + FTS5 + entities + rules) package."""

from serafima_memory_engine_fts.engine import ENGINE_ID, SCHEMA_VERSION, FtsMemoryEngine
from serafima_memory_engine_fts.plugin import MemoryEngineFtsPlugin, create

__all__ = [
    "ENGINE_ID",
    "FtsMemoryEngine",
    "MemoryEngineFtsPlugin",
    "SCHEMA_VERSION",
    "create",
]

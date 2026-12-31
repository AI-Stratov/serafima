"""Shared utilities for offline evaluation benchmarks."""

from __future__ import annotations

import asyncio
import ctypes
import json
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from serafima_plugin_api import CallContext, JsonObject

try:
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]


class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _windows_peak_rss_mb() -> float:
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return 0.0
    kernel32 = windll.kernel32
    get_process = kernel32.GetCurrentProcess
    get_process.argtypes = []
    get_process.restype = ctypes.c_void_p
    get_info = getattr(kernel32, "K32GetProcessMemoryInfo", None)
    if get_info is None:
        psapi = getattr(windll, "psapi", None)
        if psapi is None:
            return 0.0
        get_info = psapi.GetProcessMemoryInfo
    get_info.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_ProcessMemoryCounters),
        ctypes.c_uint32,
    ]
    get_info.restype = ctypes.c_int
    counters = _ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    handle = get_process()
    if not get_info(handle, ctypes.byref(counters), counters.cb):
        return 0.0
    return round(float(counters.PeakWorkingSetSize) / (1024.0 * 1024.0), 2)


def rss_mb() -> float:
    if resource is None:
        return _windows_peak_rss_mb()
    usage = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if sys.platform == "darwin":
        return round(usage / (1024.0 * 1024.0), 2)
    return round(usage / 1024.0, 2)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


class StaticContextResolver:
    def __init__(
        self,
        blocks: list[JsonObject] | None = None,
        *,
        applied_rule_ids: list[str] | None = None,
    ) -> None:
        self._blocks = list(blocks) if blocks is not None else []
        self._applied_rule_ids = list(applied_rule_ids) if applied_rule_ids else []

    async def resolve(
        self, payload: JsonObject, context: CallContext | None = None
    ) -> JsonObject:
        _ = (payload, context)
        result: JsonObject = {"blocks": list(self._blocks)}
        if self._applied_rule_ids:
            result["applied_rule_ids"] = list(self._applied_rule_ids)
        return result


def run_json_cli(fn: Callable[[], Awaitable[JsonObject] | dict[str, Any]]) -> int:
    result = fn()
    if asyncio.iscoroutine(result):
        data = asyncio.run(result)
    else:
        data = result
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0

#!/usr/bin/env python3
"""CLI to summarize or export TraceStore records as JSONL or OTLP/JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST_BACKEND = ROOT.parent / "platform" / "host" / "src" / "backend"
if HOST_BACKEND.is_dir() and str(HOST_BACKEND) not in sys.path:
    sys.path.insert(0, str(HOST_BACKEND))

from infrastructure.runtime.observability import (  # noqa: E402
    export_benchmark_traces,
    export_jsonl,
    export_otlp_json,
    summarize_metrics,
)
from infrastructure.runtime.trace import TraceStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export Serafima TraceStore")
    parser.add_argument("--trace-db", required=True, type=Path)
    parser.add_argument(
        "--format", choices=("jsonl", "otlp", "summary", "benchmark"), default="summary"
    )
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--epoch", default=None)
    args = parser.parse_args(argv)

    store = TraceStore.open_inspect(args.trace_db)
    try:
        if args.format == "summary":
            print(
                json.dumps(
                    summarize_metrics(store, epoch=args.epoch),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.output is None:
            parser.error("--output is required for jsonl, otlp, and benchmark formats")
        if args.format == "benchmark":
            counts = export_benchmark_traces(store, args.output, epoch=args.epoch)
            print(
                json.dumps({"format": "benchmark", **counts, "dir": str(args.output)})
            )
            return 0
        if args.format == "jsonl":
            count = export_jsonl(store, args.output, epoch=args.epoch)
            print(
                json.dumps(
                    {"format": "jsonl", "records": count, "path": str(args.output)}
                )
            )
            return 0
        otlp = export_otlp_json(store, args.output, epoch=args.epoch)
        print(
            json.dumps(
                {
                    "format": "otlp",
                    "spans": len(
                        otlp["resourceSpans"][0]["scopeSpans"][0]["spans"]  # type: ignore[index]
                    ),
                    "path": str(args.output),
                }
            )
        )
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())

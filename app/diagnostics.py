"""Local, rotating JSONL diagnostics. Never log inputs, URLs or response text."""

import json
import os
import time
from contextvars import ContextVar
from itertools import count
from pathlib import Path
from threading import Lock

LOG = Path(__file__).resolve().parents[1] / "benchmark-logs" / "requests.jsonl"
_active = ContextVar("request_metrics", default=None)
_lock = Lock()
_ids = count(1)


def source_status(status):
    record = _active.get()
    if (
        record is not None
        and isinstance(status, int)
        and len(record["source_statuses"]) < 32
    ):
        record["source_statuses"].append(status)


def extracted(n):
    record = _active.get()
    if record is not None:
        record["extracted_slices"] = n


def _write(record):
    try:
        with _lock:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            if LOG.exists() and LOG.stat().st_size >= 5_000_000:
                LOG.replace(LOG.with_suffix(".previous.jsonl"))
            with LOG.open("a", encoding="utf8") as stream:
                stream.write(json.dumps(record, separators=(",", ":")) + "\n")
    except OSError:
        pass  # A full disk must not break retrieval.


class Diagnostics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        if (
            scope["type"] != "http"
            or path not in ("/find", "/inspect", "/open")
            or os.getenv("SEEKR_DIAGNOSTICS") == "0"
        ):
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        entry = dict(
            id=next(_ids),
            time_ms=time.time_ns() // 1000000,
            endpoint=path,
            status=500,
            source_statuses=[],
            error="internal",
        )
        token = _active.set(entry)
        body = bytearray()

        async def capture(message):
            if message["type"] == "http.response.start":
                entry["status"] = message["status"]
            elif message["type"] == "http.response.body":
                body.extend(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, capture)
            try:
                data = json.loads(body)
                entry["response_bytes"] = len(body)
                entry["estimated_tokens"] = (len(body.decode("utf8")) + 3) // 4
                code = data.get("error", {}).get("code")
                entry["error"] = (
                    code
                    if code in (None, "blocked", "internal", "not_found", "unsupported")
                    else "other"
                )
                entry["warnings"] = [
                    w["code"]
                    for w in data.get("warnings", [])
                    if w.get("code")
                    in (
                        "partial",
                        "login_required",
                        "not_found",
                        "outdated",
                        "injection",
                        "other",
                    )
                ]
                if "results" in data:
                    entry["results"] = len(data["results"])
                if "outline" in data:
                    entry["returned_slices"] = len(data["outline"])
                if data.get("kind") in ("chart", "table", "section"):
                    entry["kind"] = data["kind"]
                    entry["slice_bytes"] = len(data["content"].encode("utf8"))
                    entry["slice_tokens"] = (len(data["content"]) + 3) // 4
            except (ValueError, TypeError, AttributeError, KeyError):
                entry["error"] = "internal"
        finally:
            _active.reset(token)
            entry["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
            _write(entry)

"""Opt-in endpoint traces. Never serialize entire requests or headers."""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from urllib.parse import quote, quote_plus, unquote
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
TRACE_FILE = ROOT / "benchmark-logs" / "traces.jsonl"
_LOCK = Lock()
_HOST = re.compile(r"(?i)[a-z0-9-]+(?=\.sites\.hack\.produck\.dev\b)")
_PRIVATE = re.compile(
    r"(?i)(?:https?://)?bench\.hack\.produck\.dev/run\S*|"
    r"[\da-f-]{36}\.[\w-]{12,}|tvly-[\w-]+|"
    r"[\w.+-]+@[\w.-]+\.[a-z]{2,}|https?://[^/\s@]+@|"
    r"\bbearer\s+\S+|\b(?:password|passwd|cookie|authorization|api[_-]?key|team[_ -]?pass|"
    r"pass_private_key|secret|resume|sig(?:nature)?|token|session|sid|access_token)"
    r"""["']?\s*[:=]\s*[^\n&]*"""
)


def redact_record(record, req):
    account = req.get("account") or {}
    secrets = [v for v in account.values() if isinstance(v, str)]
    secrets.extend(
        part.partition("=")[2].strip() for part in account.get("cookie", "").split(";")
    )
    settings = dotenv_values(ROOT / ".env", interpolate=False)
    for key in (
        "TAVILY_API_KEY",
        "TEAM_PASS",
        "TEAM_PASSWORD",
        "PASS_PRIVATE_KEY",
        "RESUME",
        "EMAIL",
    ):
        secrets.extend((settings.get(key), os.getenv(key)))
    for url in (
        req.get("url"),
        (req.get("source") or {}).get("search_url"),
        account.get("login_url"),
    ):
        if isinstance(url, str):
            secrets.extend(
                m[0].rsplit("-", 1)[-1]
                for m in _HOST.finditer(url)
                if len(m[0].rsplit("-", 1)[-1]) >= 6
            )
    variants = sorted(
        {s for v in secrets if v for s in (v, quote(v, safe=""), quote_plus(v))},
        key=len,
        reverse=True,
    )

    def clean(value):
        if isinstance(value, list):
            return [clean(x) for x in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        if not isinstance(value, str):
            return value
        if "%" in value and (
            _HOST.search(unquote(value)) or _PRIVATE.search(unquote(value))
        ):
            value = unquote(value)
        value = _PRIVATE.sub("[redacted]", _HOST.sub("masked", value))
        for secret in variants:
            value = value.replace(secret, "*")
        return value

    return clean(record)


def append_trace(path, timestamp, incoming, outgoing):
    try:
        req = json.loads(incoming)
        if not isinstance(req, dict):
            req = {}
    except ValueError:
        req = {}
    try:
        reply = json.loads(outgoing)
    except ValueError:
        reply = {"error": {"code": "internal"}}
    try:
        record = redact_record(
            dict(
                query=req.get("query") if isinstance(req.get("query"), str) else None,
                role=req.get("role") if isinstance(req.get("role"), str) else None,
                url=req.get("url") if isinstance(req.get("url"), str) else None,
                result_urls=[r["url"] for r in reply.get("results", [])],
                outline=[
                    {"title": r["title"], "slice_id": r["slice_id"]}
                    for r in reply.get("outline", [])
                ],
                slice_id=reply.get("slice_id")
                or (
                    req.get("slice_id")
                    if isinstance(req.get("slice_id"), str)
                    else None
                ),
                content=reply.get("content"),
                warnings=reply.get("warnings", []),
                error=reply.get("error"),
            ),
            req,
        )
    except Exception:
        record = {"error": "trace_redaction_failed"}
    line = json.dumps(
        dict(time=timestamp, endpoint=path, **record), separators=(",", ":")
    )
    with _LOCK:
        TRACE_FILE.parent.mkdir(exist_ok=True, parents=True)
        with TRACE_FILE.open("a", encoding="utf8") as stream:
            stream.write(line + "\n")


class Trace:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        if (
            os.getenv("TRACE") != "1"
            or scope["type"] != "http"
            or path not in ("/find", "/inspect", "/open")
            or scope.get("method") != "POST"
        ):
            return await self.app(scope, receive, send)
        timestamp = datetime.now(timezone.utc).isoformat()
        incoming, outgoing = bytearray(), bytearray()

        async def read():
            m = await receive()
            incoming.extend(m.get("body", b""))
            return m

        async def write(m):
            outgoing.extend(m.get("body", b""))
            await send(m)

        try:
            await self.app(scope, read, write)
        finally:
            try:
                append_trace(path, timestamp, incoming, outgoing)
            except Exception:
                # Trace failures must never change an engine reply.
                pass

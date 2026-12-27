"""Local, rotating JSONL diagnostics. Only empty scoped searches include a redacted response preview."""

import json
import re
from html import unescape
from urllib.parse import parse_qsl, unquote, urlsplit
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

# Only allowlisted, non-sensitive scalar counters/timings are recorded here.
_SAFE_FIELDS = {
    "source_format",
    "document_bytes",
    "table_count",
    "detected_year_count",
    "cache_hit",
    "render_attempted",
    "login_attempted",
    "login_succeeded",
    "error_category",
    "parse_stage",
}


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
    if record is not None and isinstance(n, int):
        record["extracted_slices"] = n


def mark(**fields):
    """Attach allowlisted local telemetry without ever logging inputs."""
    record = _active.get()
    if record is None:
        return
    for key, value in fields.items():
        if key not in _SAFE_FIELDS:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            record[key] = value


def add_ms(field, seconds):
    record = _active.get()
    if record is None or field not in {
        "dns_ms",
        "fetch_ms",
        "parse_ms",
        "render_ms",
        "ranking_ms",
    }:
        return
    try:
        amount = max(0.0, float(seconds) * 1000.0)
    except (TypeError, ValueError):
        return
    record[field] = round(float(record.get(field, 0.0)) + amount, 2)


def error_category(value, *, only_if_unset=False):
    if not isinstance(value, str) or len(value) > 40:
        return
    record = _active.get()
    if record is None:
        return
    if only_if_unset and record.get("error_category") not in (None, "none"):
        return
    record["error_category"] = value


PREVIEW_LIMIT = 20 * 1024


def capture_enabled():
    return _active.get() is not None


def _redact_preview(raw, request):
    # Decode common escapes before filtering, including truncated responses.
    text = raw[:PREVIEW_LIMIT].decode("utf-8", "ignore")
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text)
    text = unescape(unquote(text.replace(r"\/", "/")))
    url = request.source.search_url
    secrets = [
        url,
        urlsplit(url).hostname,
        request.query,
        *[v for _, v in parse_qsl(urlsplit(url).query) if len(v) > 3],
        os.getenv("TAVILY_API_KEY"),
        os.getenv("TEAM_PASS"),
        os.getenv("TEAM_PASSWORD"),
    ]
    if request.account:
        secrets.extend(request.account.model_dump().values())
        for pair in request.account.cookie.split(";"):
            secrets.append(pair.partition("=")[2].strip())
    text = re.sub(
        r"""(?i)(?:https?://|//|/run#)[^\s<>"']+|(?<![\w.-])[\w.-]+\.sites\.hack\.produck\.dev""",
        "[URL]",
        text,
    )
    # Drop scripts, comments, forms and header lines, even at the cutoff.
    text = re.sub(
        r"(?is)<!--.*?(?:-->|\Z)|<(script|style|form)\b.*?(?:</\1\s*>|\Z)|<input\b[^>]*(?:>|\Z)",
        "[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?im)^[ \t]*(?:set-cookie|cookie|authorization)\s*:.*$", "[REDACTED]", text
    )
    text = re.sub(
        r"""(?i)\b(?:password|passwd|cookie|authorization|api[_ -]?key|team[_ -]?pass(?:word)?|access[_-]?token|token|secret|sig|sid|csrf|session(?:id)?|value)\b["']?\s*[:=]\s*(?:"[^"]*(?:"|\Z)|'[^']*(?:'|\Z)|[^,\n}<]*)""",
        "[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)\b(?:tvly-|sk-|bearer\s+)[\w.-]+|[0-9a-f-]{36}\.[\w-]{8,}",
        "[REDACTED]",
        text,
    )
    for secret in sorted(set(filter(None, secrets)), key=len, reverse=True):
        text = text.replace(secret, "*")
    return text.encode("utf-8", "ignore")[:PREVIEW_LIMIT].decode("utf-8", "ignore")


def empty_search(request, page):
    record = _active.get()
    if record is None or page is None:
        return
    try:
        media = (
            (page.mime if page.source_type is None else page.source_type)
            .split(";", 1)[0]
            .strip()
            .lower()
        )
        preview = dict(
            status=page.status,
            content_type=media
            if re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", media)
            else "MISSING",
        )
        if (
            media.startswith(
                ("text/", "application/json", "application/xml", "application/xhtml")
            )
            or media.endswith(("+json", "+xml"))
            or not media
        ):
            preview["body"] = _redact_preview(page.body, request)
        else:
            preview["body"] = "[NON-TEXT OMITTED]"
        preview["truncated"] = len(page.body) > PREVIEW_LIMIT
        record["empty_search"] = preview
    except Exception:
        # Never emit exception text or fall back to raw bytes.
        record["empty_search"] = {
            "status": page.status,
            "body": "MISSING",
            "content_type": "MISSING",
        }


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
        request_id = next(_ids)
        entry = dict(
            id=request_id,
            request_id=request_id,
            time_ms=time.time_ns() // 1000000,
            endpoint=path,
            status=500,
            source_statuses=[],
            source_status=None,
            source_format=None,
            error="internal",
            error_category="none",
            total_ms=0.0,
            dns_ms=0.0,
            fetch_ms=0.0,
            parse_ms=0.0,
            render_ms=0.0,
            ranking_ms=0.0,
            document_bytes=0,
            table_count=0,
            detected_year_count=0,
            extracted_slices=0,
            returned_slices=0,
            cache_hit=False,
            render_attempted=False,
            login_attempted=False,
            login_succeeded=False,
            warnings=[],
            warning_codes=[],
            estimated_tokens=0,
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
                if code and entry.get("error_category") in (None, "none"):
                    entry["error_category"] = code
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
                entry["warning_codes"] = entry["warnings"]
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
                entry["error_category"] = "serialization"
        finally:
            _active.reset(token)
            entry["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 2)
            entry["total_ms"] = entry["elapsed_ms"]
            if entry["source_statuses"]:
                entry["source_status"] = entry["source_statuses"][-1]
            entry["warning_codes"] = list(entry.get("warnings", []))
            _write(entry)

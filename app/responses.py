"""Shared contract error handling, deadlines and response limits."""

import asyncio

from fastapi import Response

from .diagnostics import error_category
from .schemas import ErrorResponse, Failure, OpenRequest

MESSAGES = dict(
    blocked="Access denied.",
    unsupported="Unsupported request or operation.",
    internal="Operation failed.",
    not_found="Page or slice not found.",
)


def error(code):
    return ErrorResponse(error=dict(code=code, message=MESSAGES[code]))


async def invalid(request, exc):
    error_category("validation")
    return Response(
        error("unsupported").model_dump_json(), media_type="application/json"
    )


async def invoke(handler, request, model, limit=65536):
    if handler is None:
        return error("unsupported")
    try:
        async with asyncio.timeout(19):
            result = await handler(request)
            try:
                result = model.model_validate(result)
                body = result.model_dump_json().encode()
            except Exception:
                error_category("validation")
                raise
            if isinstance(request, OpenRequest) and result.slice_id != request.slice_id:
                error_category("slice_mismatch")
                return error("not_found")
            if len(body) > limit:
                error_category("response_too_large")
                return error("unsupported")
            return Response(body, media_type="application/json")
    except Failure as exc:
        error_category(exc.code, only_if_unset=True)
        return error(exc.code)
    except (asyncio.TimeoutError, TimeoutError):
        error_category("timeout", only_if_unset=True)
        return error("internal")
    except Exception:
        # Provider exceptions may include credentials or tokenized URLs.
        error_category("internal", only_if_unset=True)
        return error("internal")

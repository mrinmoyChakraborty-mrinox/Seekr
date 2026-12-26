"""Shared contract error handling, deadlines and response limits."""

import asyncio

from fastapi import Response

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
    return Response(
        error("unsupported").model_dump_json(), media_type="application/json"
    )


async def invoke(handler, request, model, limit=65536):
    if handler is None:
        return error("unsupported")
    try:
        async with asyncio.timeout(19):
            result = await handler(request)
            result = model.model_validate(result)
            body = result.model_dump_json().encode()
            if isinstance(request, OpenRequest) and result.slice_id != request.slice_id:
                return error("not_found")
            if len(body) > limit:
                return error("unsupported")
            return Response(body, media_type="application/json")
    except Failure as exc:
        return error(exc.code)
    except Exception:
        # Provider exceptions may include credentials or tokenized URLs.
        return error("internal")

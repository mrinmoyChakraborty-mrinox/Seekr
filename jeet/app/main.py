import asyncio
from typing import Awaitable, Callable

from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError

from .evidence import open_page as open_handler
from .outline import inspect_page as inspect_handler
from .schemas import (
    ErrorResponse,
    Failure,
    FindRequest,
    FindResponse,
    InspectRequest,
    InspectResponse,
    OpenRequest,
    OpenResponse,
)

Find = Callable[[FindRequest], Awaitable[FindResponse]]
Open = Callable[[OpenRequest], Awaitable[OpenResponse]]
Inspect = Callable[[InspectRequest], Awaitable[InspectResponse]]

MESSAGES = dict(
    blocked="Access denied.",
    unsupported="Unsupported request or operation.",
    internal="Operation failed.",
    not_found="Page or slice not found.",
)


def error(code):
    return ErrorResponse(error=dict(code=code, message=MESSAGES[code]))


def create_app(
    find: Find | None = None,
    open_slice: Open | None = open_handler,
    inspect_page: Inspect | None = inspect_handler,
):
    api = FastAPI(redirect_slashes=False, title="ContextLens")

    @api.exception_handler(RequestValidationError)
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
                if (
                    isinstance(request, OpenRequest)
                    and result.slice_id != request.slice_id
                ):
                    return error("not_found")
                if len(body) > limit:
                    return error("unsupported")
                return Response(body, media_type="application/json")
        except Failure as exc:
            return error(exc.code)
        except Exception:
            # Provider exceptions may include credentials or tokenized URLs.
            return error("internal")

    @api.post("/find", response_model=FindResponse | ErrorResponse)
    async def discover(req: FindRequest):
        return await invoke(find, req, FindResponse)

    @api.post("/inspect", response_model=InspectResponse | ErrorResponse)
    async def preview(req: InspectRequest):
        return await invoke(inspect_page, req, InspectResponse)

    @api.post("/open", response_model=OpenResponse | ErrorResponse)
    async def read(req: OpenRequest):
        return await invoke(open_slice, req, OpenResponse, 262144)

    return api


app = create_app()

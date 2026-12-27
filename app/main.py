from typing import Awaitable, Callable

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from .diagnostics import Diagnostics
from .trace import Trace
from .discovery import find as find_handler
from .evidence import open_page as open_handler
from .find import make_router, router
from .outline import inspect_page as inspect_handler
from .responses import invalid, invoke
from .schemas import (
    ErrorResponse,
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


def create_app(
    find: Find | None = None,
    open_slice: Open | None = open_handler,
    inspect_page: Inspect | None = inspect_handler,
):
    api = FastAPI(redirect_slashes=False, title="ContextLens")

    api.add_middleware(Diagnostics)
    api.add_middleware(Trace)
    api.add_exception_handler(RequestValidationError, invalid)
    api.include_router(router if find is find_handler else make_router(find))

    @api.post("/inspect", response_model=InspectResponse | ErrorResponse)
    async def preview(req: InspectRequest):
        return await invoke(inspect_page, req, InspectResponse)

    @api.post("/open", response_model=OpenResponse | ErrorResponse)
    async def read(req: OpenRequest):
        return await invoke(open_slice, req, OpenResponse, 262144)

    return api


app = create_app(find=find_handler)

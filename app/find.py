"""Standalone search server and shared /find router."""

from fastapi import APIRouter, FastAPI
from fastapi.exceptions import RequestValidationError

from .discovery import find
from .responses import invalid, invoke
from .schemas import ErrorResponse, FindRequest, FindResponse


def make_router(handler):
    router = APIRouter()

    @router.post("/find", response_model=FindResponse | ErrorResponse)
    async def discover(req: FindRequest):
        return await invoke(handler, req, FindResponse)

    return router


router = make_router(find)
app = FastAPI(redirect_slashes=False)
app.add_exception_handler(RequestValidationError, invalid)
app.include_router(router)

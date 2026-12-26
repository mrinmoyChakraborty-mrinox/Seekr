"""Run with python -m uvicorn app.find:app --host 127.0.0.1 --port 8787
Or import router into the shared FastAPI application.
"""
import asyncio
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response
from .discovery import discover, valid
from .ranking import encode

router = APIRouter()


def error(code, message):
    return JSONResponse({"error":{"code":code,"message":message}})


@router.post("/find")
async def find(request: Request):
    try:
        async with asyncio.timeout(18):
            try:
                body = await request.json()
            except ValueError:
                body = None
            if not valid(body):
                return error("unsupported","Invalid find request.")
            data = await asyncio.to_thread(lambda: encode(discover(body)))
            return Response(data, media_type="application/json")
    except PermissionError:
        return error("blocked","Search access denied.")
    except TimeoutError:
        return error("internal","Search timed out.")
    except Exception:
        return error("internal","Search unavailable.")


app = FastAPI(redirect_slashes=False)
app.include_router(router)

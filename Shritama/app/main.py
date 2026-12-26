from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI

from .find import router

load_dotenv(Path(__file__).resolve().parents[1] / ".env", encoding="utf-8-sig", override=False)
app = FastAPI(redirect_slashes=False)
app.include_router(router)

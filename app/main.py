from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import initialize_database
from app.routes.web import router


APP_DIR = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    yield


app = FastAPI(title="Gestion immobilière", lifespan=lifespan)
app.include_router(router)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import engine, initialize_database
from app.routes.web import router
from app.routes.contacts import router as contacts_router
from app.routes.imports import router as imports_router
from app.routes.inventory import router as inventory_router
from app.routes.inspections import router as inspections_router
from app.routes.listings import router as listings_router
from app.services.text_index import start_text_indexer, stop_text_indexer
from app.services.library import start_library_scanner, stop_library_scanner
from app.services.call_import import start_call_watcher, stop_call_watcher
from app.services.mail_imap import start_mail_scheduler, stop_mail_scheduler
from app.routes.interactions import router as interactions_router
from app.routes.landlord import router as landlord_router
from app.routes.property_merge import router as property_merge_router


APP_DIR = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    start_text_indexer(engine=engine, config=settings)
    start_library_scanner(engine, settings)
    start_call_watcher(engine, settings)
    start_mail_scheduler(engine, settings)
    try:
        yield
    finally:
        stop_mail_scheduler()
        stop_call_watcher()
        stop_library_scanner()
        stop_text_indexer()


app = FastAPI(title="Gestion immobilière", lifespan=lifespan)
app.include_router(router)
app.include_router(contacts_router)
app.include_router(imports_router)
app.include_router(inventory_router)
app.include_router(inspections_router)
app.include_router(listings_router)
app.include_router(interactions_router)
app.include_router(landlord_router)
app.include_router(property_merge_router)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

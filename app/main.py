import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app import errors
from app.services import demo, demo_host
from app.demo_proxy import DemoProxyMiddleware
from sqlmodel import Session

from app.db import engine, initialize_database
from app.services.contacts import link_all_leases
from app.routes.web import router
from app.routes.contacts import router as contacts_router
from app.routes.imports import router as imports_router
from app.routes.inventory import router as inventory_router
from app.routes.inspections import router as inspections_router
from app.routes.inspection_signing import router as inspection_signing_router
from app.routes.listings import router as listings_router
from app.routes.demo import router as demo_router
from app.services.tempfiles import use_temp_dir
from app.services.text_index import start_text_indexer, stop_text_indexer
from app.services.library import start_library_scanner, stop_library_scanner
from app.services.call_import import start_call_watcher, stop_call_watcher
from app.services.mail_imap import start_mail_scheduler, stop_mail_scheduler
from app.services.calendar_sync import request_sync, start_calendar_sync, stop_calendar_sync
from app.routes.interactions import router as interactions_router
from app.routes.landlord import router as landlord_router
from app.routes.property_merge import router as property_merge_router
from app.routes.calendar import router as calendar_router
from app.routes.pwa import router as pwa_router
from app.routes.admin import router as admin_router
from app.routes.auth import router as auth_router
from app.routes.bank import router as bank_router
from app.routes.candidates import router as candidates_router
from app.routes.letters import router as letters_router
from app.routes.my_templates import router as my_templates_router
from app.routes.bank_accounts import router as bank_accounts_router
from app.routes.checklists import router as checklists_router
from app.routes.updates import router as updates_router
from app.routes.bookings import router as bookings_router
from app.routes.diagnostics import router as diagnostics_router
from app.routes.access_items import router as access_items_router
from app.routes.property_contracts import router as property_contracts_router
from app.routes.loans import router as loans_router
from app.routes.maintenance import router as maintenance_router
from app.routes.claims import router as claims_router
from app.routes.entities import router as entities_router
from app.routes.portal import router as portal_router
from app.routes.api import router as api_router
from app.middleware import EmptyQueryMiddleware, ReadOnlyMiddleware, SecurityMiddleware, SignatureChoiceMiddleware, SignInMiddleware
from app.services.backups import start_backup_scheduler, stop_backup_scheduler
from app.services.rent_mail import start_rent_mail_scheduler, stop_rent_mail_scheduler
from app.services.push import start_push_scheduler, stop_push_scheduler
from app.services.monitoring import start_monitoring, stop_monitoring
from app.services.updates import start_update_watcher, stop_update_watcher


APP_DIR = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app: FastAPI):
    use_temp_dir(settings.tmp_path)
    if demo.active():
        demo.restore()  # every start of the demo begins with the pristine data
    initialize_database()
    with Session(engine) as session:
        link_all_leases(session)
    start_text_indexer(engine=engine, config=settings)
    start_library_scanner(engine, settings)
    start_call_watcher(engine, settings)
    start_monitoring(engine, settings)
    if not demo.active():  # the demo sends nothing and talks to no other server
        start_mail_scheduler(engine, settings)
        start_calendar_sync(engine, settings)
        start_backup_scheduler(settings)
        start_rent_mail_scheduler(engine, settings)
        start_push_scheduler(engine, settings)
        start_update_watcher(engine, settings)
        demo_host.start(settings)  # the demo of the sign-in page (DEMO_ENABLED)
    try:
        yield
    finally:
        demo_host.stop()
        stop_monitoring()
        stop_update_watcher()
        stop_push_scheduler()
        stop_rent_mail_scheduler()
        stop_backup_scheduler()
        stop_calendar_sync()
        stop_mail_scheduler()
        stop_call_watcher()
        stop_library_scanner()
        stop_text_indexer()
        from app.services.updates import exit_if_restarting

        exit_if_restarting()  # after an update from the interface: systemd starts the new code


# No generated /docs or /redoc pages: they load Swagger from a CDN (nothing may come from another
# site, and the Pi may be offline); the API is described in docs/api.md and /openapi.json.
app = FastAPI(title="Gestion immobilière", lifespan=lifespan, docs_url=None, redoc_url=None)

# Changes that can modify what the Nextcloud calendars show.
_CALENDAR_CHANGES = re.compile(
    r"^/(properties/new|properties/\d+/(edit|events|tasks|tenants|merge)|agenda|settings/calendar)"
)


class CalendarChangesMiddleware:
    """After a successful POST that may change events, tasks or deadlines,
    ask the Nextcloud calendar worker to synchronize (pure ASGI: responses,
    downloads included, pass through untouched)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or not _CALENDAR_CHANGES.match(scope["path"])
        ):
            await self.app(scope, receive, send)
            return
        status = {"code": 500}

        async def watch(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        await self.app(scope, receive, watch)
        if status["code"] < 400:
            request_sync()


errors.install(app)
app.add_middleware(SignatureChoiceMiddleware)
app.add_middleware(EmptyQueryMiddleware)
app.add_middleware(CalendarChangesMiddleware)
app.add_middleware(ReadOnlyMiddleware)
app.add_middleware(SignInMiddleware)
app.add_middleware(DemoProxyMiddleware)  # a demo visitor's requests go to the demo, before sign-in
app.add_middleware(SecurityMiddleware)  # added last: runs first

app.include_router(router)
app.include_router(contacts_router)
app.include_router(imports_router)
app.include_router(inventory_router)
app.include_router(inspections_router)
app.include_router(inspection_signing_router)
app.include_router(listings_router)
app.include_router(interactions_router)
app.include_router(landlord_router)
app.include_router(property_merge_router)
app.include_router(calendar_router)
app.include_router(pwa_router)
app.include_router(admin_router)
app.include_router(auth_router)
app.include_router(bank_router)
app.include_router(candidates_router)
app.include_router(letters_router)
app.include_router(my_templates_router)
app.include_router(bank_accounts_router)
app.include_router(checklists_router)
app.include_router(updates_router)
app.include_router(bookings_router)
app.include_router(diagnostics_router)
app.include_router(access_items_router)
app.include_router(property_contracts_router)
app.include_router(loans_router)
app.include_router(maintenance_router)
app.include_router(claims_router)
app.include_router(entities_router)
app.include_router(portal_router)
app.include_router(api_router)
app.include_router(demo_router)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

"""Readable error pages for classic (full page) form submissions and links.

HTMX requests, ``fetch`` calls and the API keep their JSON ``{"detail": ...}`` answers (the
interface shows them in a toast). A browser navigation, such as a plain ``<form method="post">``,
gets an HTML page with the message and a « Retour » button that keeps what was typed.
"""

import re

from fastapi import FastAPI, Request
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

INVALID_FORM = "Le formulaire est incomplet ou une valeur n’est pas valide."

DEFAULT_MESSAGES = {
    400: "La demande n’a pas pu être traitée.",
    401: "Connectez-vous pour continuer.",
    403: "Vous n’avez pas accès à cette page.",
    404: "Cette page n’existe pas ou l’élément a été supprimé.",
    405: "Cette action n’est pas disponible ici.",
    409: "L’élément a été modifié entre-temps. Rechargez la page et réessayez.",
    413: "Le fichier envoyé est trop volumineux.",
    429: "Trop de tentatives. Patientez un instant avant de réessayer.",
}

TITLES = {
    403: "Accès refusé",
    404: "Page introuvable",
    413: "Fichier trop volumineux",
    429: "Trop de tentatives",
}


def wants_page(request: Request) -> bool:
    """True for a browser navigation (link, classic form), false for HTMX, fetch and the API."""
    if request.headers.get("hx-request") or request.url.path.startswith("/api/"):
        return False
    mode = request.headers.get("sec-fetch-mode")
    if mode is not None:
        return mode == "navigate"
    return "text/html" in request.headers.get("accept", "")


# Messages raised by Python itself (int(""), a 31st of February...) that a route passed on with
# str(exc): technical English, replaced by a plain French sentence.
TECHNICAL = re.compile(
    r"invalid literal for|could not convert|Invalid isoformat|is out of range|must be in \d|"
    r"does not match format|unconverted data remains|ConversionSyntax|InvalidOperation|"
    r"values to unpack|object has no attribute|NoneType|unsupported operand|"
    r"^(Not Found|Forbidden|Bad Request|Method Not Allowed|Unauthorized)$"
)
INVALID_VALUE = "Une valeur saisie n’est pas valide (nombre ou date). Vérifiez le formulaire."


def message_for(status: int, detail) -> str:
    """A French sentence for the user: the route's own message, else a default per status."""
    if isinstance(detail, str) and detail.strip():
        if not TECHNICAL.search(detail):
            return detail
        if status == 400:
            return INVALID_VALUE
    return DEFAULT_MESSAGES.get(status, "L’action n’a pas pu être effectuée.")


def _page(request: Request, status: int, message: str, headers=None):
    from app.routes.web import templates

    return templates.TemplateResponse(
        request=request,
        name="error.html",
        context={"status": status, "title": TITLES.get(status, "Action impossible"), "message": message},
        status_code=status,
        headers=headers,
    )


async def on_http_error(request: Request, exc: StarletteHTTPException):
    if exc.status_code < 400:
        return await http_exception_handler(request, exc)
    if not wants_page(request):
        if isinstance(exc.detail, str) and TECHNICAL.search(exc.detail) and not request.url.path.startswith("/api/"):
            return JSONResponse({"detail": message_for(exc.status_code, exc.detail)}, status_code=exc.status_code,
                                headers=getattr(exc, "headers", None))
        return await http_exception_handler(request, exc)
    return _page(request, exc.status_code, message_for(exc.status_code, exc.detail), getattr(exc, "headers", None))


async def on_invalid_request(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/"):
        return await request_validation_exception_handler(request, exc)
    if wants_page(request):
        return _page(request, 422, INVALID_FORM + " Revenez en arrière pour le corriger.")
    return JSONResponse({"detail": INVALID_FORM}, status_code=422)


def install(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, on_http_error)
    app.add_exception_handler(RequestValidationError, on_invalid_request)

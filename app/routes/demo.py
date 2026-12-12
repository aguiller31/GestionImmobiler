"""Demo pages.

In the demo server (DEMO_MODE=1): the guided tour, the sample bank statement and « Réinitialiser
la démo »; elsewhere they do not exist (404). In the real application (DEMO_ENABLED): « Découvrir
la démo » from the sign-in page (/demo/essayer) and « Quitter la démo » (/demo/quitter).
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _render
from app.demo_proxy import MARKER, PREFIX
from app.services import auth, demo, demo_host

router = APIRouter()


def _demo_only() -> None:
    if not demo.active():
        raise HTTPException(status_code=404)


@router.get("/demo", response_class=HTMLResponse)
def demo_page(request: Request, session: Session = Depends(get_session)):
    _demo_only()
    chapters = demo.tour(session)
    steps = [step for chapter in chapters for step in chapter["steps"]]
    return _render(request, "demo.html", session, chapters=chapters, steps=steps,
                   can_reset=demo.can_reset(), seeded_on=demo.seeded_on(),
                   reset=request.query_params.get("reset"))


@router.get("/demo/releve-exemple.csv")
def demo_statement(session: Session = Depends(get_session)):
    _demo_only()
    return Response(demo.sample_statement(session), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="releve-exemple.csv"'})


@router.post("/demo/reset")
def demo_reset():
    _demo_only()
    if not demo.restore():
        raise HTTPException(status_code=409, detail="Aucune copie d’origine des données de démo à restaurer.")
    return RedirectResponse("/demo?reset=1", status_code=303)


# ---------------------------------------------------------------- the demo offered by the real application
WAITING = {
    "seeding": ("Préparation de la démo…", "Création des biens, locataires et documents fictifs : jusqu’à une minute "
                "la première fois."),
    "starting": ("Démarrage de la démo…", "Encore quelques secondes."),
}


def _safe_next(raw: str | None) -> str:
    return raw if raw and raw.startswith("/") and not raw.startswith("//") else "/demo"


@router.get("/demo/essayer", response_class=HTMLResponse)
def demo_try(request: Request):
    """« Découvrir la démo »: start it if needed, wait for it, then send this browser into it."""
    if not demo_host.enabled():
        raise HTTPException(status_code=404)
    state = demo_host.ensure_started()
    target = _safe_next(request.query_params.get("suite"))
    if state == "ready":
        response = RedirectResponse(target, status_code=303)
        secure = request.url.scheme == "https"
        response.set_cookie(MARKER, "1", httponly=True, samesite="lax", secure=secure)
        if f"{PREFIX}current_user_id" not in request.cookies:  # Claire, the first user of the demo data
            response.set_cookie(f"{PREFIX}current_user_id", "1", httponly=True, samesite="lax", secure=secure)
        response.headers["Cache-Control"] = "no-store"
        return response
    from app.routes.web import templates

    title, text = WAITING.get(state, ("La démo n’est pas disponible", demo_host.error_message()))
    response = templates.TemplateResponse(request=request, name="demo_wait.html", context={
        "title": title, "text": text, "waiting": state != "error", "status": state,
    }, status_code=200 if state != "error" else 503)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/demo/quitter")
def demo_leave(request: Request, session: Session = Depends(get_session)):
    """Back to the real application: forget the visit and every cookie of the demo."""
    target = "/login" if auth.sign_in_enabled(session) else "/"
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(MARKER)
    for name in request.cookies:
        if name.startswith(PREFIX):
            response.delete_cookie(name)
    return response

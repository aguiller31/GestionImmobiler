"""Demo mode pages: the guided tour, the sample bank statement and « Réinitialiser la démo ».
Outside demo mode (DEMO_MODE unset) they do not exist (404)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session

from app.db import get_session
from app.routes.web import _render
from app.services import demo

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

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlmodel import Session
from starlette.templating import Jinja2Templates

from app.db import get_session
from app.models import KeyInfo, Property, User
from app.services.key_info import (
    add_key_info as add_key_info_service,
    delete_key_info as delete_key_info_service,
    edit_key_info as edit_key_info_service,
    get_key_info,
    list_key_infos,
    move_key_info as move_key_info_service,
)
from app.services.properties import (
    create_property as create_property_service,
    get_property_for_member,
    list_related_properties,
    list_user_apartments,
    list_user_properties,
    parse_property_form,
    property_form_values,
    update_property as update_property_service,
)
from app.services.users import (
    create_user as create_user_service,
    delete_user as delete_user_service,
    list_users,
    rename_user as rename_user_service,
)


APP_DIR = Path(__file__).parent.parent
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
router = APIRouter()


def _current_user(request: Request, session: Session) -> User | None:
    raw_id = request.cookies.get("current_user_id")
    if not raw_id or not raw_id.isdigit():
        return None
    return session.get(User, int(raw_id))


def _require_user(request: Request, session: Session) -> User:
    user = _current_user(request, session)
    if user is None:
        raise HTTPException(status_code=303, headers={"Location": "/users"})
    return user


def _member_property(
    session: Session, property_id: int, user_id: int
) -> Property:
    try:
        return get_property_for_member(session, property_id, user_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _member_key_info(
    session: Session, property_id: int, key_info_id: int
) -> KeyInfo:
    try:
        return get_key_info(session, property_id, key_info_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _render(
    request: Request,
    template: str,
    session: Session,
    **context,
) -> HTMLResponse:
    context.update(users=list_users(session), current_user=_current_user(request, session))
    return templates.TemplateResponse(
        request=request,
        name=template,
        context=context,
    )


def _render_users(
    request: Request, session: Session, error: str | None = None, status_code: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="users.html",
        context={
            "users": list_users(session),
            "current_user": _current_user(request, session),
            "error": error,
        },
        status_code=status_code,
    )


def _render_property_form(
    request: Request,
    session: Session,
    user: User,
    property_: Property | None = None,
    values: dict[str, str] | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    form_values = values or property_form_values(property_)
    apartments = list_user_apartments(session, user.id)
    context = {
        "users": list_users(session),
        "current_user": user,
        "property": property_,
        "values": form_values,
        "apartments": apartments,
        "error": error,
    }
    return templates.TemplateResponse(
        request=request,
        name="property_form.html",
        context=context,
        status_code=status_code,
    )


def _form_values(form) -> dict[str, str]:
    fields = (
        "kind",
        "name",
        "address",
        "lot",
        "surface_m2",
        "floor",
        "purchase_price",
        "purchase_date",
        "notes",
        "parent_id",
        "archived",
    )
    return {name: str(form.get(name, "")) for name in fields}


def _render_key_info_list(
    request: Request, property_: Property, session: Session
) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_list.html",
        context={
            "property": property_,
            "key_infos": list_key_infos(session, property_.id),
        },
    )


@router.get("/", response_class=HTMLResponse)
def dashboard(request: Request, session: Session = Depends(get_session)):
    user = _current_user(request, session)
    property_cards = list_user_properties(session, user.id) if user is not None else []
    return _render(
        request,
        "dashboard.html",
        session,
        properties=property_cards,
    )


@router.get("/users", response_class=HTMLResponse)
def users_page(request: Request, session: Session = Depends(get_session)):
    return _render_users(request, session)


@router.post("/users")
async def create_user(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if not name:
        return _render_users(request, session, "Le nom est obligatoire.", 400)
    try:
        user = create_user_service(session, name)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 400)
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "current_user_id",
        str(user.id),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/users/select")
async def select_user(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    raw_id = str(form.get("user_id", ""))
    user = session.get(User, int(raw_id)) if raw_id.isdigit() else None
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        "current_user_id",
        str(user.id),
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/users/{user_id}/rename")
async def rename_user(
    user_id: int, request: Request, session: Session = Depends(get_session)
):
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    form = await request.form()
    name = str(form.get("name", "")).strip()
    if not name:
        return _render_users(request, session, "Le nom est obligatoire.", 400)
    try:
        rename_user_service(session, user, name)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 400)
    return RedirectResponse("/users", status_code=303)


@router.post("/users/{user_id}/delete")
def delete_user(
    user_id: int, request: Request, session: Session = Depends(get_session)
):
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable")
    try:
        delete_user_service(session, user)
    except ValueError as exc:
        return _render_users(request, session, str(exc), 409)
    response = RedirectResponse("/users", status_code=303)
    if _current_user(request, session) is None:
        response.delete_cookie("current_user_id")
    return response


@router.get("/properties/new", response_class=HTMLResponse)
def new_property_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _render_property_form(request, session, user)


@router.post("/properties/new")
async def create_property(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    try:
        values = parse_property_form(form, user, session)
    except ValueError as exc:
        return _render_property_form(
            request,
            session,
            user,
            values=_form_values(form),
            error=str(exc),
            status_code=400,
        )
    property_ = create_property_service(session, user.id, values)
    return RedirectResponse(f"/properties/{property_.id}", status_code=303)


@router.get("/properties/{property_id}/edit", response_class=HTMLResponse)
def edit_property_page(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    return _render_property_form(request, session, user, property_)


@router.post("/properties/{property_id}/edit")
async def edit_property(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        values = parse_property_form(form, user, session)
    except ValueError as exc:
        return _render_property_form(
            request,
            session,
            user,
            property_,
            _form_values(form),
            str(exc),
            400,
        )
    update_property_service(session, property_, values)
    return RedirectResponse(f"/properties/{property_id}", status_code=303)


@router.get("/properties/{property_id}", response_class=HTMLResponse)
def property_page(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    related = list_related_properties(session, property_, user.id)
    return _render(
        request,
        "property_detail.html",
        session,
        property=property_,
        related_properties=related,
        key_infos=list_key_infos(session, property_id),
    )


@router.post("/properties/{property_id}/key-info")
async def add_key_info(
    property_id: int, request: Request, session: Session = Depends(get_session)
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    form = await request.form()
    try:
        add_key_info_service(
            session,
            property_id,
            str(form.get("label", "")),
            str(form.get("value", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_key_info_list(request, property_, session)


@router.get(
    "/properties/{property_id}/key-info/{key_info_id}/edit",
    response_class=HTMLResponse,
)
def edit_key_info_form(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_edit.html",
        context={"property": property_, "key_info": key_info},
    )


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/edit",
    response_class=HTMLResponse,
)
async def edit_key_info(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    form = await request.form()
    try:
        edit_key_info_service(
            session,
            key_info,
            str(form.get("label", "")),
            str(form.get("value", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return templates.TemplateResponse(
        request=request,
        name="partials/key_info_row.html",
        context={"property": property_, "key_info": key_info},
    )


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/delete",
    response_class=HTMLResponse,
)
def delete_key_info(
    property_id: int,
    key_info_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    delete_key_info_service(session, key_info)
    return Response(content="", media_type="text/html")


@router.post(
    "/properties/{property_id}/key-info/{key_info_id}/move/{direction}",
    response_class=HTMLResponse,
)
def move_key_info(
    property_id: int,
    key_info_id: int,
    direction: str,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _require_user(request, session)
    property_ = _member_property(session, property_id, user.id)
    key_info = _member_key_info(session, property_id, key_info_id)
    try:
        move_key_info_service(session, property_id, key_info, direction)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _render_key_info_list(request, property_, session)

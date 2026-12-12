"""Sign-in pages: login/logout and « Sécurité » (password, authenticator, signed-in devices)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlmodel import Session, select

from app.db import get_session
from app.models import Passkey, User
from app.routes.web import _render, _require_user, templates
from app.services import auth, demo_host, passkeys

router = APIRouter()


def _safe_next(raw) -> str:
    target = str(raw or "/")
    if not target.startswith("/") or target.startswith("//") or "\\" in target or target.startswith("/login"):
        return "/"
    return target


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _login_page(request, session, error=None, status_code=200):
    users = list(session.exec(select(User).where(User.password_hash.is_not(None)).order_by(User.name)).all())
    return templates.TemplateResponse(
        request=request, name="login.html", status_code=status_code,
        context={
            "sign_in_users": users, "error": error, "next": _safe_next(request.query_params.get("next")),
            "has_passkeys": session.exec(select(Passkey.id).limit(1)).first() is not None,
            "demo_offered": demo_host.enabled(),
        },
    )


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session = Depends(get_session)):
    if not auth.sign_in_enabled(session):
        return RedirectResponse("/", status_code=303)
    return _login_page(request, session)


@router.post("/login")
async def login(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    key = _client_key(request)
    if auth.login_limiter.blocked(key):
        return _login_page(request, session, "Trop d’essais : réessayez dans quelques minutes.", 429)
    raw_id = str(form.get("user_id", ""))
    user = session.get(User, int(raw_id)) if raw_id.isdigit() else None
    password = str(form.get("password", ""))
    ok = user is not None and auth.check_password(password, user.password_hash)
    if ok and user.totp_secret and not auth.check_totp(user.totp_secret, str(form.get("code", ""))):
        auth.login_limiter.failed(key)
        return _login_page(request, session, "Code à 6 chiffres incorrect.", 400)
    if not ok:
        auth.login_limiter.failed(key)
        return _login_page(request, session, "Utilisateur ou mot de passe incorrect.", 400)
    auth.login_limiter.reset(key)
    token = auth.open_session(session, user, auth.device_label(request.headers.get("user-agent")))
    response = RedirectResponse(_safe_next(form.get("next")), status_code=303)
    _set_session_cookie(request, response, token)
    return response


def _set_session_cookie(request: Request, response, token: str) -> None:
    response.set_cookie(
        auth.SESSION_COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
        samesite="lax", secure=request.url.scheme == "https",
    )


def _site(request: Request) -> tuple[str, str]:
    """WebAuthn site id (host name) and origin of the address the browser uses."""
    return request.url.hostname or "localhost", f"{request.url.scheme}://{request.url.netloc}"


@router.post("/login/passkey/options")
def passkey_login_options(request: Request, session: Session = Depends(get_session)):
    if not auth.sign_in_enabled(session):
        raise HTTPException(status_code=404)
    return passkeys.request_options(_site(request)[0])


@router.post("/login/passkey")
async def passkey_login(request: Request, session: Session = Depends(get_session)):
    key = _client_key(request)
    if auth.login_limiter.blocked(key):
        return JSONResponse({"error": "Trop d’essais : réessayez dans quelques minutes."}, status_code=429)
    try:
        payload = await request.json()
        user = passkeys.authenticate(session, payload, *_site(request))
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        auth.login_limiter.failed(key)
        message = str(exc) if isinstance(exc, ValueError) else "Réponse du navigateur illisible."
        return JSONResponse({"error": message}, status_code=400)
    auth.login_limiter.reset(key)
    token = auth.open_session(session, user, auth.device_label(request.headers.get("user-agent")))
    response = JSONResponse({"redirect": _safe_next(payload.get("next"))})
    _set_session_cookie(request, response, token)
    return response


@router.post("/logout")
def logout(request: Request, session: Session = Depends(get_session)):
    auth.close_session(session, request.cookies.get(auth.SESSION_COOKIE))
    response = RedirectResponse("/login" if auth.sign_in_enabled(session) else "/", status_code=303)
    response.delete_cookie(auth.SESSION_COOKIE)
    return response


# ------------------------------------------------------------------ security


def _security(request, session, user, error=None, message=None, pending_secret=None, status_code=200):
    others = [
        other for other in session.exec(select(User).where(User.password_hash.is_(None)).order_by(User.name)).all()
        if other.id != user.id
    ]
    from app.config import settings
    from app.services.users import is_admin

    if not is_admin(session, user, settings.admin_username):
        others = []  # only the administrator gives first passwords
    response = _render(
        request, "security.html", session,
        me=user, sign_in=auth.sign_in_enabled(session),
        sessions=auth.list_sessions(session, user.id),
        current_session_id=getattr(request.state, "session_id", None),
        others=others, error=error, message=message, pending_secret=pending_secret,
        totp_uri=auth.totp_uri(pending_secret, user.name) if pending_secret else None,
        min_password=auth.MIN_PASSWORD, passkeys=passkeys.list_passkeys(session, user.id),
    )
    response.status_code = status_code
    return response


@router.get("/settings/security", response_class=HTMLResponse)
def security_page(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _security(request, session, user)


@router.post("/settings/security/password")
async def change_password(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    if user.password_hash and not auth.check_password(str(form.get("current", "")), user.password_hash):
        return _security(request, session, user, error="Mot de passe actuel incorrect.", status_code=400)
    first = not auth.sign_in_enabled(session)
    try:
        auth.set_password(session, user, str(form.get("password", "")), str(form.get("confirm", "")))
    except ValueError as exc:
        return _security(request, session, user, error=str(exc), status_code=400)
    if first:  # sign-in starts now: open a session so this browser stays signed in
        token = auth.open_session(session, user, auth.device_label(request.headers.get("user-agent")))
        response = RedirectResponse("/settings/security?saved=password", status_code=303)
        _set_session_cookie(request, response, token)
        return response
    return RedirectResponse("/settings/security?saved=password", status_code=303)


@router.post("/settings/security/users/{user_id}/password")
async def set_first_password(user_id: int, request: Request, session: Session = Depends(get_session)):
    """Give a first password to another user (only while they have none)."""
    user = _require_user(request, session)
    from app.config import settings
    from app.services.users import is_admin

    if not is_admin(session, user, settings.admin_username):
        raise HTTPException(status_code=403, detail="Seul l’administrateur peut gérer les utilisateurs.")
    other = session.get(User, user_id)
    if other is None or other.password_hash:
        raise HTTPException(status_code=404, detail="Utilisateur introuvable ou déjà protégé")
    form = await request.form()
    try:
        auth.set_password(session, other, str(form.get("password", "")), str(form.get("confirm", "")))
    except ValueError as exc:
        return _security(request, session, user, error=f"{other.name} : {exc}", status_code=400)
    return RedirectResponse("/settings/security?saved=other", status_code=303)


@router.post("/settings/security/totp/start", response_class=HTMLResponse)
def totp_start(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    return _security(request, session, user, pending_secret=auth.new_totp_secret())


@router.post("/settings/security/totp/enable")
async def totp_enable(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    secret = str(form.get("secret", ""))
    if not user.password_hash:
        return _security(request, session, user, error="Choisissez d’abord un mot de passe.", status_code=400)
    if not auth.check_totp(secret, str(form.get("code", ""))):
        return _security(request, session, user, error="Code incorrect : vérifiez l’heure du téléphone et réessayez.",
                         pending_secret=secret if len(secret) == 32 else None, status_code=400)
    user.totp_secret = secret
    session.add(user)
    session.commit()
    return RedirectResponse("/settings/security?saved=totp", status_code=303)


@router.post("/settings/security/totp/disable")
async def totp_disable(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    form = await request.form()
    if not auth.check_password(str(form.get("current", "")), user.password_hash):
        return _security(request, session, user, error="Mot de passe incorrect.", status_code=400)
    user.totp_secret = None
    session.add(user)
    session.commit()
    return RedirectResponse("/settings/security?saved=totp-off", status_code=303)


@router.post("/settings/security/sessions/{session_id}/revoke")
def revoke(session_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    auth.revoke_session(session, user.id, session_id)
    return RedirectResponse("/settings/security#devices", status_code=303)


@router.post("/settings/security/sessions/revoke-others")
def revoke_others(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    auth.revoke_other_sessions(session, user.id, getattr(request.state, "session_id", None))
    return RedirectResponse("/settings/security#devices", status_code=303)


@router.post("/settings/security/passkeys/options")
def passkey_options(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    if not user.password_hash:
        raise HTTPException(status_code=400, detail="Choisissez d’abord un mot de passe.")
    return passkeys.creation_options(session, user, _site(request)[0])


@router.post("/settings/security/passkeys")
async def passkey_add(request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    try:
        passkeys.register(session, user, await request.json(), *_site(request))
    except (ValueError, TypeError, KeyError, IndexError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else "Réponse du navigateur illisible."
        return JSONResponse({"error": message}, status_code=400)
    return {"redirect": "/settings/security?saved=passkey#passkeys"}


@router.post("/settings/security/passkeys/{passkey_id}/delete")
def passkey_delete(passkey_id: int, request: Request, session: Session = Depends(get_session)):
    user = _require_user(request, session)
    passkeys.delete_passkey(session, user.id, passkey_id)
    return RedirectResponse("/settings/security#passkeys", status_code=303)

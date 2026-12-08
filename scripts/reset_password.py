#!/usr/bin/env python
"""Remove a user's password and authenticator code (forgotten password).

    python -m scripts.reset_password "Alice"

The user then signs in again by choosing a new password in « Sécurité » from a signed-in
session of another user; when nobody has a password left, sign-in is off again.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlmodel import Session, select  # noqa: E402

from app.db import engine, initialize_database  # noqa: E402
from app.models import User, UserSession  # noqa: E402


def reset_password(session: Session, name: str) -> User:
    user = session.exec(select(User).where(User.name == name)).first()
    if user is None:
        raise ValueError(f"Utilisateur introuvable : {name}")
    user.password_hash = None
    user.totp_secret = None
    for row in session.exec(select(UserSession).where(UserSession.user_id == user.id)).all():
        session.delete(row)
    session.add(user)
    session.commit()
    return user


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("name", help="Nom de l’utilisateur, tel qu’affiché dans l’application")
    args = parser.parse_args()
    initialize_database()
    with Session(engine) as session:
        try:
            reset_password(session, args.name)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    print(f"Mot de passe de « {args.name} » supprimé.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

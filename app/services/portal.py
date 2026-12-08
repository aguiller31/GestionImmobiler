"""Tenant portal (« Espace locataire »): a secret link, without account, where a tenant sees
their lease, their payments, downloads their receipts and reports a problem.

Only the SHA-256 of the link's token is stored: the landlord sees the link once, when it is
created, and can revoke it (or create a new one) at any time. A lease that ended more than three
months ago no longer opens.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import MemberRole, Property, PropertyMember, Task, Tenant, User

GRACE_DAYS = 92
MAX_REPORT = 2000


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_link(session: Session, tenant: Tenant) -> str:
    """A new secret token for the tenant (the previous link stops working)."""
    token = secrets.token_urlsafe(24)
    tenant.portal_token_hash = _hash(token)
    session.add(tenant)
    session.commit()
    return token


def revoke(session: Session, tenant: Tenant) -> None:
    tenant.portal_token_hash = None
    session.add(tenant)
    session.commit()


def find(session: Session, token: str, today: date | None = None) -> Tenant | None:
    if not token or len(token) > 64:
        return None
    tenant = session.exec(select(Tenant).where(Tenant.portal_token_hash == _hash(token))).first()
    today = today or date.today()
    if tenant is None or (tenant.lease_end and tenant.lease_end + timedelta(days=GRACE_DAYS) < today):
        return None
    return tenant


def landlord(session: Session, property_id: int) -> User | None:
    return session.exec(
        select(User).join(PropertyMember, PropertyMember.user_id == User.id)
        .where(PropertyMember.property_id == property_id, PropertyMember.role == MemberRole.OWNER)
        .order_by(User.id)
    ).first()


def report(session: Session, tenant: Tenant, property_: Property, text: str) -> Task:
    """The tenant's report becomes a task of the property."""
    text = " ".join(text.split())[:MAX_REPORT]
    if len(text) < 5:
        raise ValueError("Décrivez le problème en quelques mots.")
    task = Task(property_id=property_.id, title=f"Signalement de {tenant.name} : {text}"[:200],
                due_date=date.today() + timedelta(days=7))
    session.add(task)
    session.commit()
    session.refresh(task)
    return task

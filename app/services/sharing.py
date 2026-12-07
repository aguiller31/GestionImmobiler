"""Sharing a property between users, with three roles:

* Propriétaire: everything, including sharing and merging;
* Gestionnaire: adds and edits everything on the property, but does not share it;
* Lecture seule: sees everything, changes nothing.
"""

from __future__ import annotations

from sqlmodel import Session, select

from app.models import MemberRole, Property, PropertyMember, User

ROLE_LABELS = {
    MemberRole.OWNER: "Propriétaire",
    MemberRole.MANAGER: "Gestionnaire",
    MemberRole.VIEWER: "Lecture seule",
}


def member_role(session: Session, property_id: int, user_id: int) -> MemberRole | None:
    member = session.get(PropertyMember, (user_id, property_id))
    return MemberRole(member.role) if member is not None else None


def can_edit(role: MemberRole | None) -> bool:
    return role in (MemberRole.OWNER, MemberRole.MANAGER)


def list_members(session: Session, property_id: int) -> list[tuple[User, MemberRole]]:
    rows = session.exec(
        select(User, PropertyMember.role)
        .join(PropertyMember, PropertyMember.user_id == User.id)
        .where(PropertyMember.property_id == property_id)
        .order_by(User.name)
    ).all()
    return [(user, MemberRole(role)) for user, role in rows]


def _owners(session: Session, property_id: int) -> int:
    return len(session.exec(
        select(PropertyMember.user_id).where(
            PropertyMember.property_id == property_id, PropertyMember.role == MemberRole.OWNER
        )
    ).all())


def set_member(session: Session, property_: Property, user_id: int, role: MemberRole) -> None:
    """Share with a user, or change their role (the last owner stays owner)."""
    if session.get(User, user_id) is None:
        raise ValueError("Utilisateur introuvable.")
    member = session.get(PropertyMember, (user_id, property_.id))
    if member is None:
        session.add(PropertyMember(user_id=user_id, property_id=property_.id, role=role))
    else:
        if member.role == MemberRole.OWNER and role != MemberRole.OWNER and _owners(session, property_.id) == 1:
            raise ValueError("Le bien doit garder au moins un propriétaire.")
        member.role = role
        session.add(member)
    session.commit()


def remove_member(session: Session, property_: Property, user_id: int) -> None:
    member = session.get(PropertyMember, (user_id, property_.id))
    if member is None:
        return
    if member.role == MemberRole.OWNER and _owners(session, property_.id) == 1:
        raise ValueError("Le bien doit garder au moins un propriétaire.")
    session.delete(member)
    session.commit()

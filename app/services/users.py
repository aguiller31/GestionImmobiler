from sqlmodel import Session, select

from app.models import Document, MemberRole, Photo, Property, PropertyMember, User


def list_users(session: Session) -> list[User]:
    return list(session.exec(select(User).order_by(User.name, User.id)).all())


def create_user(session: Session, name: str) -> User:
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Le nom doit contenir entre 1 et 100 caractères.")
    user = User(name=name)
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def rename_user(session: Session, user: User, name: str) -> User:
    name = name.strip()
    if not name or len(name) > 100:
        raise ValueError("Le nom doit contenir entre 1 et 100 caractères.")
    user.name = name
    session.add(user)
    session.commit()
    return user


def delete_user(session: Session, user: User) -> None:
    uploaded_document = session.exec(
        select(Document.id).where(Document.uploaded_by == user.id)
    ).first()
    uploaded_photo = session.exec(
        select(Photo.id).where(Photo.uploaded_by == user.id)
    ).first()
    if uploaded_document is not None or uploaded_photo is not None:
        raise ValueError(
            "Cet utilisateur a déposé des documents ou des photos et ne peut pas être supprimé."
        )

    memberships = list(
        session.exec(
            select(PropertyMember).where(PropertyMember.user_id == user.id)
        ).all()
    )
    for membership in memberships:
        if membership.role != MemberRole.OWNER:
            continue
        other_members = list(
            session.exec(
                select(PropertyMember)
                .where(
                    PropertyMember.property_id == membership.property_id,
                    PropertyMember.user_id != user.id,
                )
                .order_by(PropertyMember.user_id)
            ).all()
        )
        other_owners = [
            member for member in other_members if member.role == MemberRole.OWNER
        ]
        if not other_owners and other_members:
            other_members[0].role = MemberRole.OWNER
            session.add(other_members[0])
        elif not other_members:
            property_ = session.get(Property, membership.property_id)
            if property_ is not None:
                session.delete(property_)

    session.delete(user)
    session.commit()


def admin_user(session: Session, admin_username: str) -> User | None:
    """The user named like ADMIN_USERNAME (case and accents ignored), if any."""
    from app.services.text import normalize

    if not admin_username.strip():
        return None
    wanted = normalize(admin_username)
    return next((user for user in list_users(session) if normalize(user.name) == wanted), None)


def is_admin(session: Session, user: User | None, admin_username: str) -> bool:
    """May manage users. Without ADMIN_USERNAME, or while no user has that name yet
    (first installation), everyone may: nobody is ever locked out."""
    if not admin_username.strip():
        return True
    admin = admin_user(session, admin_username)
    if admin is None:
        return True
    return user is not None and user.id == admin.id

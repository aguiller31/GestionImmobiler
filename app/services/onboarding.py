"""The "Premiers pas" checklist shown on the dashboard until it is complete.

Every step is computed from existing data (nothing is stored) in a single
query made of EXISTS sub-selects, so the dashboard cost does not grow with
the amount of data.
"""

from sqlalchemy import exists, select as sa_select
from sqlmodel import Session

from app.models import Contact, Document, MailAccount, Tenant


def getting_started(session: Session, user_id: int, property_ids: list[int]) -> dict:
    """``{"steps": [...], "done": int, "total": int, "complete": bool}``.

    Each step is ``{"key", "title", "hint", "url", "done"}``; ``url`` points
    to the page where the step is done.
    """
    first_property = property_ids[0] if property_ids else None
    ids = property_ids or [-1]
    row = session.execute(
        sa_select(
            exists().where(Tenant.property_id.in_(ids)),
            exists().where(Tenant.property_id.in_(ids), Tenant.rent_due_day.is_not(None)),
            exists().where(Document.property_id.in_(ids), Document.trashed_at.is_(None)),
            exists().where(Contact.user_id == user_id),
            exists().where(MailAccount.user_id == user_id),
        )
    ).one()
    has_tenant, has_due_day, has_document, has_contact, has_mail = (bool(value) for value in row)
    property_url = f"/properties/{first_property}" if first_property else "/properties/new"
    steps = [
        {
            "key": "property",
            "title": "Ajouter votre premier bien",
            "hint": "Appartement, parking, cave… seuls le nom et l’adresse sont obligatoires.",
            "url": "/properties/new",
            "done": bool(property_ids),
        },
        {
            "key": "tenant",
            "title": "Enregistrer un locataire",
            "hint": "Loyer, charges et date d’entrée : le tableau de bord calcule vos revenus.",
            "url": f"{property_url}#sec-tenants" if first_property else property_url,
            "done": has_tenant,
        },
        {
            "key": "rent",
            "title": "Activer le suivi des loyers",
            "hint": "Indiquez le jour d’échéance du loyer : vous serez prévenu·e des retards.",
            "url": f"{property_url}#sec-tenants" if first_property else property_url,
            "done": has_due_day,
        },
        {
            "key": "document",
            "title": "Ranger un premier document",
            "hint": "Bail, facture, diagnostic… glissez vos PDF ou photos dans le bien.",
            "url": f"{property_url}/documents" if first_property else property_url,
            "done": has_document,
        },
        {
            "key": "contact",
            "title": "Ajouter un contact",
            "hint": "Syndic, agence, artisan : retrouvez-les avec leurs échanges.",
            "url": "/contacts",
            "done": has_contact,
        },
        {
            "key": "mail",
            "title": "Relier votre boîte e-mail (facultatif)",
            "hint": "Les e-mails échangés avec vos contacts s’affichent dans chaque bien.",
            "url": "/settings/mail",
            "done": has_mail,
        },
    ]
    done = sum(step["done"] for step in steps)
    return {"steps": steps, "done": done, "total": len(steps), "complete": done == len(steps)}

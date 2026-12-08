"""Electronic check-in/out report: signatures, a copy to the tenant, the tenant's remarks, and
signing from home.

1. On the day, once the report is finalized, the landlord and the tenant sign on the screen (a
   finger on a phone or a tablet). Each signature keeps the SHA-256 of the report's content at
   that moment (``content_hash``): reopening the report to change it removes the signatures.
2. When both have signed, the signed report is printed as a PDF (``report_pdf``), filed with the
   property's documents and can be sent to the tenant by e-mail; the tenant also finds it in
   their portal.
3. During the 10 days after an entry report, and during the first month of the heating period
   for the heating, the tenant can ask to complete it (article 3-2 of the loi du 6 juillet 1989):
   the remark is added to the report and becomes a task for the landlord.
4. Instead of signing on the day, the tenant can get a link: they read the report with its photos
   and sign from home. Only the token's SHA-256 is stored; a link signs once and expires.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app.inventory_enums import INVENTORY_CONDITION_LABELS
from app.models import (
    Inspection,
    InspectionItem,
    InspectionKind,
    InspectionMeter,
    InspectionRemark,
    InspectionRoom,
    InspectionSignature,
    InspectionSigningLink,
    InspectionStatus,
    Property,
    Task,
    Tenant,
)
from app.services import signature as signature_svc
from app.timeutil import utcnow

ROLES = {"landlord": "Le bailleur ou son mandataire", "tenant": "Le locataire"}
LINK_DAYS = 14
REMARK_DAYS = 10
MAX_REMARK = 3000
# Months of the heating period: a report signed then gives a month for the heating from signing.
HEATING_MONTHS = (10, 11, 12, 1, 2, 3, 4)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def content_hash(session: Session, inspection: Inspection) -> str:
    """SHA-256 of what the report says: header, meters, rooms and elements, in order."""
    rooms = session.exec(select(InspectionRoom).where(InspectionRoom.inspection_id == inspection.id)
                         .order_by(InspectionRoom.sort_order, InspectionRoom.id)).all()
    items = session.exec(select(InspectionItem).where(InspectionItem.inspection_id == inspection.id)
                         .order_by(InspectionItem.sort_order, InspectionItem.id)).all()
    meters = session.exec(select(InspectionMeter).where(InspectionMeter.inspection_id == inspection.id)
                          .order_by(InspectionMeter.id)).all()
    content = {
        "kind": inspection.kind.value, "date": inspection.inspection_date.isoformat(),
        "furnished": inspection.is_furnished, "present": inspection.present_people,
        "keys": [inspection.keys_count, inspection.keys_notes], "notes": inspection.general_notes,
        "meters": [[meter.kind.value, meter.label, meter.reading, meter.unit] for meter in meters],
        "rooms": [[room.id, room.name, room.general_condition.value if room.general_condition else None, room.notes]
                  for room in rooms],
        "items": [[item.room_id, item.label, item.quantity, item.condition.value if item.condition else None,
                   item.comment] for item in items],
    }
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def signatures(session: Session, inspection_id: int) -> list[InspectionSignature]:
    return list(session.exec(select(InspectionSignature).where(InspectionSignature.inspection_id == inspection_id)
                             .order_by(InspectionSignature.signed_at, InspectionSignature.id)).all())


def is_signed(rows: list[InspectionSignature]) -> bool:
    """Signed by the landlord and at least one tenant."""
    roles = {row.role for row in rows}
    return {"landlord", "tenant"} <= roles


def signed_on(rows: list[InspectionSignature]) -> date | None:
    """The day the report became fully signed (the last of the first landlord and tenant signatures)."""
    if not is_signed(rows):
        return None
    first = {}
    for row in rows:
        first.setdefault(row.role, row.signed_at)
    return max(first.values()).date()


def is_valid(session: Session, inspection: Inspection, rows: list[InspectionSignature]) -> bool:
    current = content_hash(session, inspection)
    return all(row.report_hash == current for row in rows)


def sign(session: Session, inspection: Inspection, role: str, name: str, raw: bytes | None = None, *,
         image: tuple[bytes, int, int] | None = None, method: str = "on_site", ip: str | None = None) -> InspectionSignature:
    """Record a signature drawn (``raw`` PNG or JPEG) or the landlord's saved one (``image``)."""
    if inspection.status != InspectionStatus.FINALIZED:
        raise ValueError("Finalisez l’état des lieux avant de le faire signer.")
    if role not in ROLES:
        raise ValueError("Signataire inconnu.")
    name = " ".join((name or "").split())[:200]
    if len(name) < 2:
        raise ValueError("Indiquez le nom de la personne qui signe.")
    jpeg, width, height = image if image is not None else signature_svc.normalize(raw or b"")
    if role == "landlord":
        for row in session.exec(select(InspectionSignature).where(
                InspectionSignature.inspection_id == inspection.id, InspectionSignature.role == "landlord")).all():
            session.delete(row)
    else:
        for row in session.exec(select(InspectionSignature).where(
                InspectionSignature.inspection_id == inspection.id, InspectionSignature.role == "tenant")).all():
            if row.name.casefold() == name.casefold():
                session.delete(row)
    row = InspectionSignature(inspection_id=inspection.id, role=role, name=name, jpeg=jpeg, width=width,
                              height=height, method=method, ip=(ip or None) and ip[:45],
                              report_hash=content_hash(session, inspection))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def clear(session: Session, inspection_id: int) -> int:
    """Remove the signatures and unused links (the report is reopened to be changed)."""
    rows = signatures(session, inspection_id)
    for row in rows:
        session.delete(row)
    for link in session.exec(select(InspectionSigningLink).where(InspectionSigningLink.inspection_id == inspection_id)).all():
        session.delete(link)
    session.commit()
    return len(rows)


# ------------------------------------------------------------------ signing from home (step 4)


def create_link(session: Session, inspection: Inspection, name: str, email: str | None,
                days: int = LINK_DAYS) -> str:
    if inspection.status != InspectionStatus.FINALIZED:
        raise ValueError("Finalisez l’état des lieux avant de l’envoyer à signer.")
    name = " ".join((name or "").split())[:200]
    if len(name) < 2:
        raise ValueError("Indiquez le nom du locataire qui signera.")
    email = (email or "").strip()[:254] or None
    if email and ("@" not in email or " " in email):
        raise ValueError("Adresse e-mail invalide.")
    token = secrets.token_urlsafe(24)
    session.add(InspectionSigningLink(inspection_id=inspection.id, token_hash=_hash_token(token), name=name,
                                      email=email, expires_at=utcnow() + timedelta(days=days)))
    session.commit()
    return token


def find_link(session: Session, token: str) -> tuple[InspectionSigningLink, Inspection] | None:
    """The link and its report while the link has not expired (it stays readable after signing,
    for the copy and the remarks)."""
    if not token or len(token) > 64:
        return None
    link = session.exec(select(InspectionSigningLink).where(InspectionSigningLink.token_hash == _hash_token(token))).first()
    if link is None or link.expires_at < utcnow():
        return None
    inspection = session.get(Inspection, link.inspection_id)
    if inspection is None or inspection.status != InspectionStatus.FINALIZED:
        return None
    return link, inspection


def sign_with_link(session: Session, link: InspectionSigningLink, inspection: Inspection, raw: bytes,
                   approved: bool, ip: str | None, name: str | None = None) -> InspectionSignature:
    if link.used_at is not None:
        raise ValueError("Ce lien a déjà servi à signer.")
    if not approved:
        raise ValueError("Cochez « J’ai lu l’état des lieux et je l’approuve » pour signer.")
    row = sign(session, inspection, "tenant", (name or "").strip() or link.name, raw, method="remote", ip=ip)
    link.used_at = utcnow()
    session.add(link)
    session.commit()
    return row


def links(session: Session, inspection_id: int) -> list[InspectionSigningLink]:
    return list(session.exec(select(InspectionSigningLink).where(InspectionSigningLink.inspection_id == inspection_id)
                             .order_by(InspectionSigningLink.created_at.desc())).all())


# ------------------------------------------------------------------ the tenant's remarks (step 3)


def remark_deadlines(inspection: Inspection, rows: list[InspectionSignature]) -> tuple[date, date] | None:
    """(last day for any remark, last day for the heating) of a signed entry report, else None."""
    day = signed_on(rows)
    if day is None or inspection.kind != InspectionKind.ENTRY:
        return None
    general = day + timedelta(days=REMARK_DAYS)
    if day.month in HEATING_MONTHS:
        heating = day + timedelta(days=30)
    else:  # the heating period starts in October: its first month
        heating = date(day.year, 10, 31)
    return general, max(general, heating)


def remarks(session: Session, inspection_id: int) -> list[InspectionRemark]:
    return list(session.exec(select(InspectionRemark).where(InspectionRemark.inspection_id == inspection_id)
                             .order_by(InspectionRemark.created_at, InspectionRemark.id)).all())


def can_remark(inspection: Inspection, rows: list[InspectionSignature], today: date | None = None) -> dict:
    """{"general": bool, "heating": bool, "until": date, "heating_until": date}, or {}."""
    deadlines = remark_deadlines(inspection, rows)
    if deadlines is None:
        return {}
    today = today or date.today()
    return {"general": today <= deadlines[0], "heating": today <= deadlines[1],
            "until": deadlines[0], "heating_until": deadlines[1]}


def add_remark(session: Session, inspection: Inspection, author: str, text: str, heating: bool,
               today: date | None = None) -> InspectionRemark:
    window = can_remark(inspection, signatures(session, inspection.id), today)
    if not window:
        raise ValueError("Seul un état des lieux d’entrée signé peut être complété.")
    if not (window["heating"] if heating else window["general"]):
        raise ValueError("Le délai pour compléter cet état des lieux est dépassé.")
    text = (text or "").strip()[:MAX_REMARK]
    if len(text) < 5:
        raise ValueError("Décrivez en quelques mots ce qu’il faut ajouter.")
    remark = InspectionRemark(inspection_id=inspection.id, author=" ".join((author or "").split())[:200] or "Locataire",
                              text=text, heating=heating)
    session.add(remark)
    property_ = session.get(Property, inspection.property_id)
    session.add(Task(property_id=property_.id, title=f"État des lieux complété par {remark.author} : {text}"[:200],
                     due_date=(today or date.today()) + timedelta(days=7)))
    session.commit()
    session.refresh(remark)
    return remark


# ------------------------------------------------------------------ the signed PDF (step 2)


def report_pdf(session: Session, inspection: Inspection) -> bytes:
    """The report as a PDF with its signatures and the tenant's remarks (text only: the photos stay
    in the app, the portal and the signing link)."""
    from app.services.simple_pdf import Line, render  # noqa: PLC0415

    property_ = session.get(Property, inspection.property_id)
    tenant = session.get(Tenant, inspection.tenant_id) if inspection.tenant_id else None
    rooms = session.exec(select(InspectionRoom).where(InspectionRoom.inspection_id == inspection.id)
                         .order_by(InspectionRoom.sort_order, InspectionRoom.id)).all()
    items = session.exec(select(InspectionItem).where(InspectionItem.inspection_id == inspection.id)
                         .order_by(InspectionItem.sort_order, InspectionItem.id)).all()
    meters = session.exec(select(InspectionMeter).where(InspectionMeter.inspection_id == inspection.id)
                          .order_by(InspectionMeter.id)).all()
    by_room: dict[int, list[InspectionItem]] = {}
    for item in items:
        by_room.setdefault(item.room_id, []).append(item)
    entry = inspection.kind == InspectionKind.ENTRY
    lines = [
        Line(f"État des lieux {'d’entrée' if entry else 'de sortie'}", size=16, bold=True, align="center"),
        Line(f"{property_.name} — {property_.address or ''}".strip(" —"), align="center", space_before=4),
        Line(f"Locataire : {tenant.name if tenant else '—'}", space_before=12),
        Line(f"Date : {inspection.inspection_date.strftime('%d/%m/%Y')} — logement "
             f"{'meublé' if inspection.is_furnished else 'non meublé'}"),
        Line(f"Personnes présentes : {inspection.present_people or '—'}"),
        Line(f"Clés remises : {inspection.keys_count if inspection.keys_count is not None else '—'}"
             f"{' — ' + inspection.keys_notes if inspection.keys_notes else ''}"),
    ]
    if inspection.general_notes:
        lines.append(Line(f"Notes générales : {inspection.general_notes}", space_before=6))
    lines.append(Line("Relevés des compteurs", size=12, bold=True, space_before=12))
    lines.extend(Line(f"• {meter.label} : {meter.reading} {meter.unit}".rstrip()) for meter in meters)
    if not meters:
        lines.append(Line("Aucun relevé."))
    for room in rooms:
        lines.append(Line(room.name, size=12, bold=True, space_before=12))
        if room.general_condition or room.notes:
            state = INVENTORY_CONDITION_LABELS[room.general_condition] if room.general_condition else ""
            lines.append(Line(" — ".join(part for part in (f"État général : {state}" if state else "", room.notes or "") if part)))
        for item in by_room.get(room.id, []):
            condition = INVENTORY_CONDITION_LABELS[item.condition] if item.condition else "—"
            quantity = f" ×{item.quantity}" if item.quantity != 1 else ""
            comment = f" — {item.comment}" if item.comment else ""
            lines.append(Line(f"• {item.label}{quantity} : {condition}{comment}"))
    notes = remarks(session, inspection.id)
    if notes:
        lines.append(Line("Compléments demandés par le locataire", size=12, bold=True, space_before=14))
        for remark in notes:
            kind = " (chauffage)" if remark.heating else ""
            lines.append(Line(f"• {remark.created_at.strftime('%d/%m/%Y')}{kind}, {remark.author} : {remark.text}"))
    rows = signatures(session, inspection.id)
    lines.append(Line("Signatures", size=12, bold=True, space_before=14))
    for row in rows:
        how = "à distance, par lien personnel" if row.method == "remote" else "sur place, à l’écran"
        lines.append(Line(f"{ROLES[row.role]} : {row.name}, le {row.signed_at.strftime('%d/%m/%Y à %H:%M')} UTC ({how})",
                          space_before=6))
        lines.append(Line(image=(row.jpeg, row.width, row.height), image_height=44))
    if not rows:
        lines.append(Line("Non signé."))
    lines.append(Line(f"Empreinte du contenu signé (SHA-256) : {content_hash(session, inspection)}", size=8,
                      space_before=12))
    if entry:
        lines.append(Line("Le locataire peut demander à compléter cet état des lieux dans les 10 jours qui suivent "
                          "sa signature, et pendant le premier mois de la période de chauffe pour le chauffage "
                          "(article 3-2 de la loi du 6 juillet 1989).", size=9, space_before=6))
    return render(lines, title="État des lieux", footer=property_.name)


def filename(inspection: Inspection) -> str:
    kind = "entree" if inspection.kind == InspectionKind.ENTRY else "sortie"
    return f"etat-des-lieux-{kind}-{inspection.inspection_date.isoformat()}-signe.pdf"


def archive(session: Session, inspection: Inspection, user_id: int | None, data_dir, max_size: int,
            library_root=None) -> int | None:
    """File the signed PDF in « Locataires et baux » and attach it to the report (the lease file
    then finds it). Returns the document id, or None if an identical file is already there."""
    import io  # noqa: PLC0415

    from app.models import DocumentCategory  # noqa: PLC0415
    from app.services.documents import upload_document  # noqa: PLC0415
    from app.services.folders import ensure_path  # noqa: PLC0415

    folder = ensure_path(session, inspection.property_id, "Locataires et baux",
                         default_category=DocumentCategory.LEASE_TENANTS)
    document, _message = upload_document(session, inspection.property_id, user_id, filename(inspection),
                                         io.BytesIO(report_pdf(session, inspection)), data_dir, max_size,
                                         folder_id=folder.id, library_root=library_root, add_duplicate=True)
    if document is None:
        return None
    document.category = DocumentCategory.LEASE_TENANTS
    inspection.source_document_id = document.id
    session.add_all([document, inspection])
    session.commit()
    return document.id


def portal_reports(session: Session, tenant: Tenant) -> list[dict]:
    """The tenant's signed reports for their portal, with the remark window of each."""
    rows = session.exec(select(Inspection).where(Inspection.tenant_id == tenant.id,
                                                 Inspection.status == InspectionStatus.FINALIZED)
                        .order_by(Inspection.inspection_date.desc())).all()
    result = []
    for inspection in rows:
        signs = signatures(session, inspection.id)
        if is_signed(signs):
            result.append({"inspection": inspection, "signed_on": signed_on(signs),
                           "window": can_remark(inspection, signs), "remarks": remarks(session, inspection.id)})
    return result


def utc_label(moment: datetime) -> str:
    return moment.strftime("%d/%m/%Y à %H:%M")

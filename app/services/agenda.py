"""To-do tasks per property and the agenda of upcoming deadlines.

The agenda gathers, for the properties of a user:
- dated events (works, general assemblies...),
- tasks with a due date,
- lease ends, the deadline to return the deposit after a departure,
- annual rent revisions (IRL) that are possible or coming up.

It costs three queries whatever the number of properties, and is also exported
as an iCalendar (.ics) file that phone and desktop calendars can import.
"""

import calendar
from datetime import date, datetime, time, timedelta, timezone

from sqlmodel import Session, select

from app.models import Event, Property, Task, Tenant
from app.services.revisions import next_revision_date
from app.services import tenant_insurance

HORIZON_DAYS = 60
LEASE_END_HORIZON_DAYS = 90
REPLY_DAYS = 7  # default delay to answer a candidate (User.candidate_reply_days)
DEPOSIT_RETURN_MONTHS = 2  # legal maximum when the inventories differ
MAX_TITLE = 200
DONE_SHOWN = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# --------------------------------------------------------------------- tasks


DETAIL_LIMITS = {"location": 200, "people": 300, "notes": 2000}


def parse_time(raw, label: str) -> str | None:
    """« HH:MM » (a time field's value) or None when empty."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return time.fromisoformat(text).strftime("%H:%M")
    except ValueError as exc:
        raise ValueError(f"L’heure « {label} » est invalide.") from exc


def parse_details(form, fields=("location", "people")) -> dict:
    """Where and with whom (and notes): free text, None when empty."""
    labels = {"location": "Le lieu", "people": "Les personnes", "notes": "Les notes"}
    values = {}
    for field in fields:
        text = str(form.get(field, "") or "").strip()
        if len(text) > DETAIL_LIMITS[field]:
            raise ValueError(f"{labels[field]} : {DETAIL_LIMITS[field]} caractères maximum.")
        values[field] = text or None
    return values


def parse_task_form(form) -> dict:
    title = str(form.get("title", "")).strip()
    if not title or len(title) > MAX_TITLE:
        raise ValueError("Décrivez la tâche (200 caractères maximum).")
    raw_due = str(form.get("due_date", "")).strip()
    try:
        due_date = date.fromisoformat(raw_due) if raw_due else None
    except ValueError as exc:
        raise ValueError("La date d’échéance est invalide.") from exc
    due_time = parse_time(form.get("due_time"), "à faire à")
    if due_time and due_date is None:
        raise ValueError("Indiquez aussi le jour pour donner une heure à la tâche.")
    return {"title": title, "due_date": due_date, "due_time": due_time,
            **parse_details(form, ("location", "people", "notes"))}


def update_task(session: Session, task: Task, values: dict) -> Task:
    for field, value in values.items():
        setattr(task, field, value)
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def details_line(item) -> str:
    """« 14:30–15:30 · 12 rue … · avec Léa » for an event or a task, empty without details."""
    start = getattr(item, "start_time", None) or getattr(item, "due_time", None)
    end = getattr(item, "end_time", None)
    parts = [f"{start}–{end}" if start and end else (start or "")]
    parts += [item.location or "", f"avec {item.people}" if item.people else ""]
    return " · ".join(part for part in parts if part)


def add_task(session: Session, property_id: int, user_id: int | None, values: dict) -> Task:
    task = Task(property_id=property_id, created_by=user_id, **values)
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def get_task(session: Session, property_id: int, task_id: int) -> Task:
    task = session.get(Task, task_id)
    if task is None or task.property_id != property_id:
        raise LookupError("Tâche introuvable")
    return task


def set_task_done(session: Session, task: Task, done: bool) -> Task:
    task.done_at = _utcnow() if done else None
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


POSTPONE_CHOICES = (1, 7, 30)  # days offered by « Reporter » in the agenda


def postpone_task(session: Session, task: Task, days: int, today: date | None = None) -> Task:
    """Move a task's due date ``days`` later, counted from today when it is already late."""
    if days not in POSTPONE_CHOICES:
        raise ValueError("Report invalide.")
    today = today or date.today()
    task.due_date = max(task.due_date or today, today) + timedelta(days=days)
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def delete_task(session: Session, task: Task) -> None:
    session.delete(task)
    session.commit()


def list_tasks(session: Session, property_id: int) -> dict:
    """``{"open": [...], "done": [...]}``: open tasks by due date (undated last),
    then the latest completed ones."""
    open_tasks = list(
        session.exec(
            select(Task)
            .where(Task.property_id == property_id, Task.done_at.is_(None))
            .order_by(Task.due_date.is_(None), Task.due_date, Task.id)
        ).all()
    )
    done_tasks = list(
        session.exec(
            select(Task)
            .where(Task.property_id == property_id, Task.done_at.is_not(None))
            .order_by(Task.done_at.desc())
            .limit(DONE_SHOWN)
        ).all()
    )
    return {"open": open_tasks, "done": done_tasks}


# -------------------------------------------------------------------- agenda


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    last = calendar.monthrange(year, month + 1)[1]
    return date(year, month + 1, min(day.day, last))


def upcoming(
    session: Session,
    properties: list[Property],
    today: date | None = None,
    horizon_days: int = HORIZON_DAYS,
    reply_days: int = REPLY_DAYS,
) -> list[dict]:
    """Deadlines from overdue ones up to ``today + horizon_days``, by date. ``reply_days``: the
    user's delay to answer a candidate (``User.candidate_reply_days``, 0: no reminder).

    Each item: ``{date, kind, title, detail, property_id, property_name, url,
    overdue, uid}``.
    """
    today = today or date.today()
    limit = today + timedelta(days=horizon_days)
    names = {item.id: item.name for item in properties}
    kinds = {item.id: item.kind for item in properties}
    property_ids = list(names)
    if not property_ids:
        return []
    items: list[dict] = []

    def add(day, kind, title, property_id, url, uid, detail=None, overdue=False, **details):
        items.append({
            "time": details.get("time"),
            "end_time": details.get("end_time"),
            "location": details.get("location"),
            "people": details.get("people"),
            "date": day,
            "kind": kind,
            "title": title,
            "detail": detail,
            "property_id": property_id,
            "property_name": names[property_id],
            "url": url,
            "overdue": overdue,
            "uid": uid,
        })

    for event in session.exec(
        select(Event)
        .where(Event.property_id.in_(property_ids), Event.date >= today, Event.date <= limit)
        .order_by(Event.date)
    ).all():
        add(event.date, "event", event.title, event.property_id,
            f"/properties/{event.property_id}#sec-events", f"event-{event.id}", event.description,
            time=event.start_time, end_time=event.end_time, location=event.location, people=event.people)
        items[-1]["event_kind"] = event.kind.value if hasattr(event.kind, "value") else event.kind

    for task in session.exec(
        select(Task)
        .where(Task.property_id.in_(property_ids), Task.done_at.is_(None),
               Task.due_date.is_not(None), Task.due_date <= limit)
        .order_by(Task.due_date)
    ).all():
        add(task.due_date, "task", task.title, task.property_id,
            f"/properties/{task.property_id}#sec-tasks", f"task-{task.id}", task.notes,
            overdue=task.due_date < today, time=task.due_time, location=task.location, people=task.people)
        items[-1]["task_url"] = f"/properties/{task.property_id}/tasks/{task.id}"

    recent = today - timedelta(days=31 * DEPOSIT_RETURN_MONTHS)
    for tenant in session.exec(
        select(Tenant).where(
            Tenant.property_id.in_(property_ids),
            (Tenant.lease_end.is_(None)) | (Tenant.lease_end >= recent),
        )
    ).all():
        url = f"/properties/{tenant.property_id}#tenant-{tenant.id}"
        if tenant.lease_end is not None:
            if today <= tenant.lease_end <= today + timedelta(days=LEASE_END_HORIZON_DAYS):
                add(tenant.lease_end, "lease_end", f"Fin du bail de {tenant.name}",
                    tenant.property_id, url, f"lease-end-{tenant.id}",
                    "Prévoir l’état des lieux de sortie et la remise des clés.")
            keys = tenant.deposit_keys_returned or tenant.lease_end
            deadline = _add_months(keys, 1 if tenant.deposit_keys_returned and tenant.deposit_conform else DEPOSIT_RETURN_MONTHS)
            if tenant.deposit_returned_on is None and tenant.deposit_cents and tenant.lease_end < today <= deadline:
                add(deadline, "deposit", f"Restituer le dépôt de garantie de {tenant.name}",
                    tenant.property_id, f"/properties/{tenant.property_id}/tenants/{tenant.id}/deposit", f"deposit-{tenant.id}",
                    "Au plus tard 1 mois après la remise des clés si l’état des lieux de sortie "
                    "est conforme, 2 mois sinon.")
        if tenant.lease_start > today:
            if tenant.lease_start <= limit:
                add(tenant.lease_start, "lease_start", f"Entrée dans les lieux de {tenant.name}",
                    tenant.property_id, url, f"lease-start-{tenant.id}",
                    "État des lieux d’entrée et remise des clés.")
            continue
        insurance_due = tenant_insurance.due_date(tenant, kinds[tenant.property_id], today)
        if insurance_due is not None and insurance_due <= limit:
            add(insurance_due, "insurance", f"Attestation d’assurance habitation de {tenant.name}",
                tenant.property_id, url, f"insurance-{tenant.id}-{insurance_due.isoformat()}",
                "À demander chaque année au locataire (obligation d’assurer le logement)."
                + (f" Dernière reçue le {tenant.insurance_checked_on.strftime('%d/%m/%Y')}."
                   if tenant.insurance_checked_on else ""),
                overdue=insurance_due < today)
            items[-1]["received_url"] = f"/properties/{tenant.property_id}/tenants/{tenant.id}/insurance"
        revision = next_revision_date(tenant, today)
        if revision is not None and revision <= limit:
            add(revision, "revision", f"Révision annuelle du loyer de {tenant.name}",
                tenant.property_id, url, f"revision-{tenant.id}-{revision.isoformat()}",
                "Possible à partir de cette date, avec l’indice IRL publié par l’INSEE.",
                overdue=revision < today)
            items[-1]["skip_url"] = f"/properties/{tenant.property_id}/tenants/{tenant.id}/revision/skip"

    from app.models import LeaseGuarantee
    from app.services.guarantees import KINDS as GUARANTEE_KINDS

    for guarantee, tenant in session.exec(
        select(LeaseGuarantee, Tenant).join(Tenant, Tenant.id == LeaseGuarantee.tenant_id).where(
            Tenant.property_id.in_(property_ids), LeaseGuarantee.ends_on.is_not(None),
            LeaseGuarantee.ends_on >= today, LeaseGuarantee.ends_on <= limit,
            (Tenant.lease_end.is_(None)) | (Tenant.lease_end > LeaseGuarantee.ends_on),
        )
    ).all():
        add(guarantee.ends_on, "guarantee", f"Fin de la garantie de {tenant.name}", tenant.property_id,
            f"/properties/{tenant.property_id}#tenant-{tenant.id}", f"guarantee-{guarantee.id}",
            f"{GUARANTEE_KINDS.get(guarantee.kind, '')} : {guarantee.name}. À renouveler ou remplacer.")

    from app.models import Diagnostic
    from app.services import diagnostics as diagnostics_svc

    by_property: dict[int, list[Diagnostic]] = {}
    for diagnostic in session.exec(select(Diagnostic).where(Diagnostic.property_id.in_(property_ids))).all():
        by_property.setdefault(diagnostic.property_id, []).append(diagnostic)
    for property_ in properties:
        latest = diagnostics_svc.latest_by_kind(by_property.get(property_.id, []))
        url = f"/properties/{property_.id}/diagnostics"
        for diagnostic in latest.values():
            if diagnostic.valid_until is not None and diagnostic.valid_until <= limit:
                label = diagnostics_svc.KINDS[diagnostic.kind]
                add(diagnostic.valid_until, "diagnostic", f"Diagnostic à refaire : {label}", property_.id, url,
                    f"diagnostic-{diagnostic.id}", f"Réalisé le {diagnostic.done_on.strftime('%d/%m/%Y')}, "
                    "à renouveler avant de signer ou renouveler un bail.", overdue=diagnostic.valid_until < today)
        ban = diagnostics_svc.rental_ban(property_, latest)
        if ban is not None and ban[1] <= limit:
            add(ban[1], "diagnostic", f"Logement classé {ban[0]} : location interdite", property_.id, url,
                f"dpe-ban-{property_.id}-{ban[0]}", "Plus de nouveau bail ni de renouvellement sans travaux de "
                "rénovation énergétique et nouveau DPE.", overdue=ban[1] < today)

    _candidate_items(session, property_ids, today, limit, reply_days, add)

    from app.services import property_contracts

    for day, title, property_id, url, uid, detail in property_contracts.agenda_items(session, property_ids, today, limit):
        add(day, "contract", title, property_id, url, uid, detail)

    items.sort(key=lambda item: (item["date"], item["time"] or "", item["property_name"], item["title"]))
    return items


def reply_days(user) -> int:
    """The user's delay to answer a candidate (no user: the default)."""
    value = getattr(user, "candidate_reply_days", None)
    return REPLY_DAYS if value is None else value


def _candidate_items(session: Session, property_ids: list[int], today: date, limit: date, reply_days: int, add) -> None:
    """Candidates: the coming visits; « Répondre à … » once ``reply_days`` passed since the last
    news from us (the candidate added or changed, the visit, the last letter sent); and once a
    candidate is retained, a reminder to send a refusal to those still waiting. Two queries."""
    from app.models import Candidate, Letter
    from app.services.candidates import CLOSED

    candidates = session.exec(
        select(Candidate).where(Candidate.property_id.in_(property_ids), Candidate.status.not_in(CLOSED))
        .order_by(Candidate.created_at)
    ).all()
    if not candidates:
        return
    start = datetime.combine(today, time.min)
    for candidate in candidates:
        if candidate.status != "accepted" and candidate.visit_at is not None and \
                start <= candidate.visit_at < datetime.combine(limit + timedelta(days=1), time.min):
            add(candidate.visit_at.date(), "visit", f"Visite de {candidate.name}", candidate.property_id,
                f"/properties/{candidate.property_id}/candidates#candidate-{candidate.id}", f"visit-{candidate.id}",
                time=candidate.visit_at.strftime("%H:%M") if candidate.visit_at.time() != time.min else None,
                people=candidate.name)

    retained: dict[int, Candidate] = {}
    for candidate in candidates:
        if candidate.status == "accepted" and (
                candidate.property_id not in retained or candidate.updated_at > retained[candidate.property_id].updated_at):
            retained[candidate.property_id] = candidate
    waiting = [candidate for candidate in candidates if candidate.status != "accepted"]
    to_refuse: set[int] = set()
    for property_id, chosen in retained.items():
        others = [candidate for candidate in waiting
                  if candidate.property_id == property_id and candidate.created_at <= chosen.updated_at]
        to_refuse.update(candidate.id for candidate in others)
        if others:
            day = chosen.updated_at.date()
            names = ", ".join(candidate.name for candidate in others[:4]) + (" …" if len(others) > 4 else "")
            add(day, "candidate_refusal",
                f"Envoyer un refus {'aux ' + str(len(others)) + ' autres candidats' if len(others) > 1 else 'à ' + others[0].name}",
                property_id, f"/properties/{property_id}/candidates", f"refusals-{property_id}-{chosen.id}",
                f"Le logement est attribué à {chosen.name} : prévenez {names} (« Écrire un refus »).",
                overdue=day < today)
    if reply_days <= 0:
        return
    pending = [candidate for candidate in waiting if candidate.id not in to_refuse]
    if not pending:
        return
    last_letter: dict[int, date] = {}
    for candidate_id, sent_on in session.exec(
        select(Letter.candidate_id, Letter.sent_on).where(
            Letter.candidate_id.in_([candidate.id for candidate in pending]), Letter.status == "sent",
            Letter.sent_on.is_not(None))
    ).all():
        last_letter[candidate_id] = max(sent_on, last_letter.get(candidate_id, sent_on))
    for candidate in pending:
        news = max(candidate.created_at.date(), candidate.updated_at.date(), last_letter.get(candidate.id, date.min))
        if candidate.visit_at is not None and candidate.visit_at.date() <= today:
            news = max(news, candidate.visit_at.date())
        elif candidate.visit_at is not None:
            continue  # a visit is planned: nothing to answer before it
        due = news + timedelta(days=reply_days)
        if due <= limit:
            add(due, "candidate_reply", f"Répondre à {candidate.name}", candidate.property_id,
                f"/properties/{candidate.property_id}/candidates#candidate-{candidate.id}",
                f"reply-{candidate.id}-{due.isoformat()}",
                f"Candidat sans nouvelle de votre part depuis le {news.strftime('%d/%m/%Y')} : "
                "proposer une visite, demander les pièces, accepter ou refuser.", overdue=due < today)


KIND_LABELS = {
    "event": "Événement",
    "task": "Tâche",
    "lease_end": "Fin de bail",
    "deposit": "Dépôt de garantie",
    "revision": "Révision du loyer",
    "guarantee": "Garantie",
    "diagnostic": "Diagnostic",
    "contract": "Contrat",
    "insurance": "Assurance du locataire",
    "lease_start": "Entrée dans les lieux",
    "visit": "Visite",
    "candidate_reply": "Candidat à recontacter",
    "candidate_refusal": "Refus à envoyer",
}


# ---------------------------------------------------------------------- ICS


def _ics_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
    )


def _fold(line: str) -> str:
    """Fold lines longer than 75 octets (RFC 5545 §3.1)."""
    data = line.encode("utf-8")
    if len(data) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def ics_span(day: date, start: str | None, end: str | None) -> list[str]:
    """DTSTART/DTEND: the whole day, or from the start time (local « floating » time, as typed) to
    the end time, one hour by default."""
    if not start:
        return [f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}"]
    begin = datetime.combine(day, time.fromisoformat(start))
    finish = datetime.combine(day, time.fromisoformat(end)) if end else begin + timedelta(hours=1)
    if finish <= begin:
        finish = begin + timedelta(hours=1)
    return [f"DTSTART:{begin.strftime('%Y%m%dT%H%M%S')}", f"DTEND:{finish.strftime('%Y%m%dT%H%M%S')}"]


def to_ics(items: list[dict], base_url: str = "") -> str:
    stamp = _utcnow().strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Gestion immobiliere//Echeances//FR",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Échéances immobilières",
    ]
    for item in items:
        from app.services import checklists

        description = "\n".join(part for part in (
            item["detail"], f"Avec : {item['people']}" if item.get("people") else "",
            checklists.text(item["checklist"]) if item.get("checklist") else "",
            base_url.rstrip("/") + item["url"] if base_url else "") if part)
        lines += [
            "BEGIN:VEVENT",
            f"UID:{item['uid']}@gestion-immobiliere",
            f"DTSTAMP:{stamp}",
            *ics_span(item["date"], item.get("time"), item.get("end_time")),
            f"SUMMARY:{_ics_escape(item['title'] + ' — ' + item['property_name'])}",
        ]
        if item.get("location"):
            lines.append(f"LOCATION:{_ics_escape(item['location'])}")
        if description:
            lines.append(f"DESCRIPTION:{_ics_escape(description)}")
        lines += checklists.ics_alarms(item)
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"

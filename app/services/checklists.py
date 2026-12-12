"""Lists of things to do and to bring on the day of an appointment: lease signing, entry and exit
inspections, visits, works, general assemblies.

Each kind has a list proposed by the application; a user can rewrite it in « Mes listes »
(``Checklist``, one row per user and kind). An appointment of the agenda (event, task, candidate
visit, move-in, end of lease) gets the list its kind or title suggests; the user can pick another
one, or none, and ticks the items as they go (``ChecklistRun``, keyed by the agenda uid).

Reminders: the morning notification (services/push.py) recalls the list of the day's appointments
and, the day before, what to prepare; the calendars (.ics, Nextcloud) get two alarms, the day
before and on the day, with the list in the description.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import Checklist, ChecklistRun, User
from app.timeutil import utcnow

KINDS = {
    "lease_signing": "Signature du bail",
    "entry_inspection": "État des lieux d’entrée",
    "exit_inspection": "État des lieux de sortie",
    "visit": "Visite",
    "works": "Travaux et interventions",
    "assembly": "Assemblée générale",
}
NONE = "none"
MAX_ITEMS = 40
MAX_LENGTH = 200

# (text, to bring?) — to do first, then to bring.
DEFAULTS: dict[str, list[tuple[str, bool]]] = {
    "lease_signing": [
        ("Imprimer le bail en autant d’exemplaires que de signataires", False),
        ("Vérifier l’attestation d’assurance habitation du locataire", False),
        ("Vérifier la réception du dépôt de garantie et du premier loyer", False),
        ("Faire signer l’acte de cautionnement, s’il y a un garant", False),
        ("Le bail imprimé", True),
        ("Les annexes : diagnostics, notice d’information, extrait du règlement de copropriété", True),
        ("Un stylo", True),
        ("Les clés, badges et télécommandes", True),
        ("Une pièce d’identité", True),
    ],
    "entry_inspection": [
        ("Relever les compteurs (électricité, eau, gaz)", False),
        ("Tester le chauffage, l’eau chaude, les prises et les équipements", False),
        ("Photographier chaque pièce", False),
        ("Remettre les clés et noter leur nombre", False),
        ("Le formulaire d’état des lieux, ou le téléphone chargé", True),
        ("L’inventaire du mobilier, si le logement est meublé", True),
        ("Un stylo", True),
        ("Toutes les clés, badges et télécommandes", True),
        ("Une lampe de poche", True),
    ],
    "exit_inspection": [
        ("Relever les compteurs (électricité, eau, gaz)", False),
        ("Comparer pièce par pièce avec l’état des lieux d’entrée", False),
        ("Récupérer toutes les clés, badges et télécommandes", False),
        ("Noter la nouvelle adresse du locataire", False),
        ("L’état des lieux d’entrée", True),
        ("Un stylo", True),
        ("Une lampe de poche", True),
        ("Le téléphone chargé, pour les photos", True),
    ],
    "visit": [
        ("Confirmer le rendez-vous la veille", False),
        ("Aérer et allumer les lumières avant l’arrivée", False),
        ("Les clés", True),
        ("La liste des documents du dossier à fournir", True),
        ("Le diagnostic de performance énergétique", True),
        ("Le montant du loyer et des charges", True),
    ],
    "works": [
        ("Prévenir le locataire du passage", False),
        ("Vérifier le devis et les horaires avec l’entreprise", False),
        ("Les clés", True),
        ("Le devis signé", True),
    ],
    "assembly": [
        ("Relire l’ordre du jour et préparer ses questions", False),
        ("La convocation et l’ordre du jour", True),
        ("Un pouvoir, si vous êtes représenté", True),
        ("Un stylo", True),
    ],
}

# Words of a title that point to a list, tried in order.
_WORDS = (
    ("exit_inspection", r"(état des lieux|etat des lieux|\bedl\b).*sortie|sortie.*(état des lieux|etat des lieux|\bedl\b)"),
    ("entry_inspection", r"état des lieux|etat des lieux|\bedl\b|remise des clés|remise des cles"),
    ("lease_signing", r"signature|signer|\bbail\b"),
    ("visit", r"\bvisite"),
    ("assembly", r"assemblée|assemblee|\bag\b"),
    ("works", r"travaux|intervention|plombier|électricien|electricien|chauffagiste|artisan|réparation|reparation"),
)
_BY_ITEM_KIND = {"visit": "visit", "lease_start": "entry_inspection", "lease_end": "exit_inspection"}
_BY_EVENT_KIND = {"works": "works", "assembly": "assembly"}


# ------------------------------------------------------------------ the lists


def _default(kind: str) -> list[dict]:
    return [{"text": text, "bring": bring} for text, bring in DEFAULTS[kind]]


def lists(session: Session, user_id: int) -> dict[str, list[dict]]:
    """{kind: [{text, bring}]}: the user's own list, else the application's."""
    result = {kind: _default(kind) for kind in KINDS}
    for row in session.exec(select(Checklist).where(Checklist.user_id == user_id)).all():
        if row.kind in KINDS:
            try:
                items = json.loads(row.items)
            except ValueError:
                continue
            result[row.kind] = [{"text": str(item["text"]), "bring": bool(item.get("bring"))}
                                for item in items if isinstance(item, dict) and item.get("text")]
    return result


def customised(session: Session, user_id: int) -> set[str]:
    return set(session.exec(select(Checklist.kind).where(Checklist.user_id == user_id)).all())


def _lines(raw: str, label: str) -> list[str]:
    lines = []
    for line in str(raw or "").splitlines():
        line = line.strip().lstrip("-•*").strip()
        if not line:
            continue
        if len(line) > MAX_LENGTH:
            raise ValueError(f"{label} : une ligne dépasse {MAX_LENGTH} caractères.")
        if line not in lines:
            lines.append(line)
    return lines


def save(session: Session, user: User, kind: str, todo: str, bring: str) -> Checklist:
    """Rewrite a list: one item per line, things to do then things to bring."""
    if kind not in KINDS:
        raise ValueError("Type de liste inconnu.")
    items = ([{"text": text, "bring": False} for text in _lines(todo, "À faire")]
             + [{"text": text, "bring": True} for text in _lines(bring, "À prendre")])
    if len(items) > MAX_ITEMS:
        raise ValueError(f"Une liste compte au plus {MAX_ITEMS} éléments.")
    row = session.exec(select(Checklist).where(Checklist.user_id == user.id, Checklist.kind == kind)).first()
    if row is None:
        row = Checklist(user_id=user.id, kind=kind, items="[]")
    row.items = json.dumps(items, ensure_ascii=False)
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    return row


def reset(session: Session, user: User, kind: str) -> None:
    """Back to the application's list."""
    row = session.exec(select(Checklist).where(Checklist.user_id == user.id, Checklist.kind == kind)).first()
    if row is not None:
        session.delete(row)
        session.commit()


# ------------------------------------------------------------------ appointments


def guess(item: dict) -> str | None:
    """The list an agenda item suggests, from its kind, then its title."""
    kind = item.get("kind")
    if kind in _BY_ITEM_KIND:
        return _BY_ITEM_KIND[kind]
    if kind not in ("event", "task"):
        return None
    event_kind = item.get("event_kind")
    title = (item.get("title") or "").lower()
    if event_kind == "inspection":
        return "exit_inspection" if "sortie" in title else "entry_inspection"
    if event_kind in _BY_EVENT_KIND:
        return _BY_EVENT_KIND[event_kind]
    for list_kind, pattern in _WORDS:
        if re.search(pattern, title):
            return list_kind
    return None


def _runs(session: Session, user_id: int, refs: list[str]) -> dict[str, ChecklistRun]:
    if not refs:
        return {}
    return {run.ref: run for run in session.exec(
        select(ChecklistRun).where(ChecklistRun.user_id == user_id, ChecklistRun.ref.in_(refs))).all()}


def _done(run: ChecklistRun | None) -> set[str]:
    if run is None or not run.done:
        return set()
    try:
        return set(json.loads(run.done))
    except ValueError:
        return set()


def build(kind: str | None, items: list[dict], run: ChecklistRun | None, ref: str) -> dict | None:
    """What is shown for one appointment: the list with what is ticked, or None."""
    chosen = run.kind if run is not None and run.kind else kind
    if not chosen or chosen == NONE or chosen not in KINDS:
        return None
    done = _done(run)
    entries = [{**item, "done": item["text"] in done} for item in items]
    return {
        "ref": ref,
        "kind": chosen,
        "label": KINDS[chosen],
        "todo": [entry for entry in entries if not entry["bring"]],
        "bring": [entry for entry in entries if entry["bring"]],
        "done_count": sum(1 for entry in entries if entry["done"]),
        "total": len(entries),
    }


def attach(session: Session, user_id: int, items: list[dict]) -> list[dict]:
    """Add ``checklist`` (see ``build``) to the agenda items that have one. Two queries in all."""
    all_lists = lists(session, user_id)
    runs = _runs(session, user_id, [item["uid"] for item in items])
    for item in items:
        run = runs.get(item["uid"])
        chosen = run.kind if run is not None and run.kind else guess(item)
        item["checklist"] = build(chosen, all_lists.get(chosen, []), run, item["uid"]) if chosen else None
    return items


_REF = re.compile(r"^[a-z][a-z-]*-\d+(-\d{4}-\d{2}-\d{2})?$")


def valid_ref(ref: str) -> bool:
    return bool(_REF.match(ref)) and len(ref) <= 80


def _run(session: Session, user_id: int, ref: str) -> ChecklistRun:
    if not valid_ref(ref):
        raise ValueError("Rendez-vous inconnu.")
    run = session.exec(select(ChecklistRun).where(ChecklistRun.user_id == user_id, ChecklistRun.ref == ref)).first()
    return run or ChecklistRun(user_id=user_id, ref=ref)


def tick(session: Session, user_id: int, ref: str, done: list[str]) -> ChecklistRun:
    """Keep what is ticked for one appointment (the whole list is sent each time)."""
    run = _run(session, user_id, ref)
    kept = [text[:MAX_LENGTH] for text in dict.fromkeys(str(value) for value in done) if text][:MAX_ITEMS]
    run.done = json.dumps(kept, ensure_ascii=False) if kept else None
    run.updated_at = utcnow()
    session.add(run)
    session.commit()
    return run


def choose(session: Session, user_id: int, ref: str, kind: str) -> ChecklistRun:
    """Use another list for this appointment (« none »: no list; empty: the one guessed)."""
    if kind and kind != NONE and kind not in KINDS:
        raise ValueError("Type de liste inconnu.")
    run = _run(session, user_id, ref)
    run.kind = kind or None
    run.updated_at = utcnow()
    session.add(run)
    session.commit()
    return run


# ------------------------------------------------------------------ reminders


def text(checklist: dict) -> str:
    """The list as plain text, for calendars."""
    lines = [f"Liste « {checklist['label']} »"]
    for title, entries in (("À faire", checklist["todo"]), ("À prendre", checklist["bring"])):
        if entries:
            lines.append(f"{title} :")
            lines += [f"{'☑' if entry['done'] else '☐'} {entry['text']}" for entry in entries]
    return "\n".join(lines)


def ics_alarms(item: dict) -> list[str]:
    """VALARMs for an item with a list: the day before and on the day (at 9:00 and 8:00 for a
    whole-day item, otherwise the day before at the same time and two hours before)."""
    checklist = item.get("checklist")
    if not checklist:
        return []
    from app.services.agenda import _ics_escape

    timed = bool(item.get("time"))
    triggers = (("-P1D", "Demain"), ("-PT2H", "Tout à l’heure")) if timed else (("-PT15H", "Demain"), ("PT8H", "Aujourd’hui"))
    lines = []
    for trigger, when in triggers:
        lines += [
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"TRIGGER:{trigger}",
            f"DESCRIPTION:{_ics_escape(when + ' : ' + item['title'] + ' — ' + checklist['label'])}",
            "END:VALARM",
        ]
    return lines


def _open(entries: list[dict]) -> list[str]:
    return [entry["text"] for entry in entries if not entry["done"]]


def reminders(session: Session, user: User, today: date, limit: int = 4) -> list[tuple[str, str, str]]:
    """Notifications (title, text, link) for the appointments of today and tomorrow that have a
    list with something left to do or bring."""
    from app.services import agenda
    from app.services.properties import list_user_properties

    properties = [item for item in list_user_properties(session, user.id) if not item.archived]
    tomorrow = today + timedelta(days=1)
    items = [item for item in agenda.upcoming(session, properties, today, horizon_days=1, reply_days=agenda.reply_days(user))
             if item["date"] in (today, tomorrow) and not item.get("overdue")]
    messages = []
    for item in attach(session, user.id, items):
        checklist = item["checklist"]
        if not checklist:
            continue
        todo, bring = _open(checklist["todo"]), _open(checklist["bring"])
        if not (todo or bring):
            continue
        when = ("Aujourd’hui" if item["date"] == today else "Demain") + (f" à {item['time']}" if item.get("time") else "")
        lines = []
        if bring:
            lines.append("À prendre : " + ", ".join(bring))
        if todo:
            lines.append("À faire : " + ", ".join(todo))
        messages.append((f"{when} : {item['title']} ({item['property_name']})", "\n".join(lines),
                         f"/agenda#{item['uid']}"))
    return messages[:limit]

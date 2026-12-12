"""Sharing « Mes modèles » between the users of the application.

A user sends a copy of some parts of their templates (the lease part, a kind of letter, the
documents asked of candidates) to another user or to all of them, with a word. The recipient finds
it in « Mes modèles » and:

- « Ajouter à mes modèles » (``merge``): what the sender added is added to theirs — own
  suggestions, clauses, choices, options and phrases, the sections and lines of the documents
  asked — and their own message is taken only if they have none. Their own settings (what is
  hidden, ticked by default, renamed, obsolete) stay as they are;
- « Remplacer les miens » (``replace``): the parts shared replace theirs;
- « Ignorer »: the share goes.

The copy is taken when sent: a later change by the sender is not seen. Nothing about a property,
a tenant or a candidate is shared, only the texts and lists of the templates.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlmodel import Session, select

from app.models import TemplateShare, User
from app.services import candidate_docs, lease_doc, user_templates

MESSAGE_LIMIT = 500
MAX_PENDING = 50  # shares waiting for one recipient
DOCUMENTS = "documents"
LEASE = "lease"


def part_label(part: str) -> str:
    from app.services.letters import KINDS  # noqa: PLC0415

    if part == LEASE:
        return "Bail"
    if part == DOCUMENTS:
        return "Pièces à demander"
    kind = part.removeprefix("letters:")
    return f"Courrier « {KINDS.get(kind, kind)} »"


def available_parts(user: User) -> list[tuple[str, str]]:
    """The parts this user changed, which can be shared: (part, label)."""
    from app.services.letters import KINDS  # noqa: PLC0415

    prefs = user_templates.load(user)
    parts = [LEASE] if prefs.get("lease") else []
    parts += [f"letters:{kind}" for kind in KINDS if (prefs.get("letters") or {}).get(kind)]
    if user.candidate_docs_tenant or user.candidate_docs_guarantor:
        parts.append(DOCUMENTS)
    return [(part, part_label(part)) for part in parts]


def snapshot(user: User, parts: list[str]) -> dict:
    """A copy of these parts of the user's templates."""
    prefs = user_templates.load(user)
    payload: dict = {}
    for part in parts:
        if part == LEASE:
            payload[LEASE] = prefs.get("lease") or {}
        elif part == DOCUMENTS:
            payload[DOCUMENTS] = {"tenant": user.candidate_docs_tenant, "guarantor": user.candidate_docs_guarantor}
        elif part.startswith("letters:"):
            kind = part.removeprefix("letters:")
            payload.setdefault("letters", {})[kind] = (prefs.get("letters") or {}).get(kind) or {}
    return payload


def payload_parts(payload: dict) -> list[str]:
    parts = [LEASE] if LEASE in payload else []
    parts += [f"letters:{kind}" for kind in payload.get("letters") or {}]
    return parts + ([DOCUMENTS] if DOCUMENTS in payload else [])


def send(session: Session, user: User, to: str, parts: list[str], message: str = "") -> int:
    """Shares ``parts`` with one user (``to``: their id) or all the others (``to`` = « all »).
    Returns the number of users it was sent to."""
    offered = {part for part, _ in available_parts(user)}
    parts = [part for part in dict.fromkeys(parts) if part in offered]
    if not parts:
        raise ValueError("Choisissez au moins une partie de vos modèles à partager.")
    message = " ".join(str(message or "").split()).strip()
    if len(message) > MESSAGE_LIMIT:
        raise ValueError(f"Le mot qui accompagne le partage : {MESSAGE_LIMIT} caractères au plus.")
    others = [other for other in session.exec(select(User).where(User.id != user.id).order_by(User.name)).all()]
    if to != "all":
        others = [other for other in others if str(other.id) == str(to)]
        if not others:
            raise ValueError("Choisissez à qui partager vos modèles.")
    if not others:
        raise ValueError("Il n’y a pas d’autre utilisateur avec qui partager.")
    payload = json.dumps(snapshot(user, parts), ensure_ascii=False, separators=(",", ":"))
    for other in others:
        waiting = session.exec(select(TemplateShare.id).where(TemplateShare.to_user_id == other.id)).all()
        if len(waiting) >= MAX_PENDING:
            raise ValueError(f"{other.name} a déjà {MAX_PENDING} partages en attente.")
        session.add(TemplateShare(from_user_id=user.id, to_user_id=other.id, payload=payload, message=message or None))
    session.commit()
    return len(others)


@dataclass
class Share:
    row: TemplateShare
    sender: str
    recipient: str
    parts: list[tuple[str, str]]
    summary: list[str]


def _summary(payload: dict) -> list[str]:
    """What the share holds, in a few words per part."""
    lines = []
    lease = payload.get(LEASE)
    if isinstance(lease, dict):
        added = sum(len((change or {}).get("add") or []) for change in (lease.get("suggest") or {}).values())
        own = len(lease.get("own") or [])
        lines.append(f"Bail : {added} suggestion(s) et {own} clause(s) à vous")
    for kind, changes in (payload.get("letters") or {}).items():
        if not isinstance(changes, dict):
            continue
        bits = []
        if changes.get("phrases"):
            bits.append(f"{len(changes['phrases'])} phrase(s)")
        if changes.get("custom"):
            bits.append(f"{len(changes['custom'])} option(s)")
        extra = sum(len(items) for items in (changes.get("extra") or {}).values())
        if extra:
            bits.append(f"{extra} choix ajouté(s)")
        if (changes.get("text") or {}).get("body"):
            bits.append("un message à soi")
        lines.append(f"{part_label('letters:' + kind)} : {', '.join(bits) or 'réglages'}")
    if isinstance(payload.get(DOCUMENTS), dict):
        lines.append("Pièces à demander : la liste du candidat et du garant")
    return lines


def _load(row: TemplateShare) -> dict:
    try:
        value = json.loads(row.payload or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _view(session: Session, row: TemplateShare) -> Share:
    sender, recipient = session.get(User, row.from_user_id), session.get(User, row.to_user_id)
    payload = _load(row)
    return Share(row, sender.name if sender else "?", recipient.name if recipient else "?",
                 [(part, part_label(part)) for part in payload_parts(payload)], _summary(payload))


def received(session: Session, user: User) -> list[Share]:
    rows = session.exec(select(TemplateShare).where(TemplateShare.to_user_id == user.id)
                        .order_by(TemplateShare.created_at.desc(), TemplateShare.id.desc())).all()
    return [_view(session, row) for row in rows]


def sent(session: Session, user: User) -> list[Share]:
    rows = session.exec(select(TemplateShare).where(TemplateShare.from_user_id == user.id)
                        .order_by(TemplateShare.created_at.desc(), TemplateShare.id.desc())).all()
    return [_view(session, row) for row in rows]


def withdraw(session: Session, user: User, share_id: int) -> None:
    """The sender takes back a share not answered yet."""
    row = session.get(TemplateShare, share_id)
    if row is None or row.from_user_id != user.id:
        raise LookupError
    session.delete(row)
    session.commit()


def ignore(session: Session, user: User, share_id: int) -> None:
    row = _mine(session, user, share_id)
    session.delete(row)
    session.commit()


def _mine(session: Session, user: User, share_id: int) -> TemplateShare:
    row = session.get(TemplateShare, share_id)
    if row is None or row.to_user_id != user.id:
        raise LookupError
    return row


def accept(session: Session, user: User, share_id: int, mode: str, parts: list[str] | None = None) -> list[str]:
    """Adds the share to the user's templates (``merge``) or replaces theirs (``replace``), for
    the ``parts`` ticked (all by default). Returns the labels of the parts taken."""
    if mode not in ("merge", "replace"):
        raise ValueError("Choix inconnu.")
    row = _mine(session, user, share_id)
    payload = _load(row)
    offered = payload_parts(payload)
    chosen = [part for part in offered if parts is None or part in parts]
    if not chosen:
        raise ValueError("Cochez au moins une partie à reprendre.")
    prefs = user_templates.load(user)
    for part in chosen:
        if part == LEASE:
            theirs = _dict(payload.get(LEASE))
            prefs["lease"] = theirs if mode == "replace" else merge_lease(prefs.get("lease") or {}, theirs)
        elif part == DOCUMENTS:
            docs = _dict(payload.get(DOCUMENTS))
            tenant, guarantor = (str(docs.get("tenant") or ""), str(docs.get("guarantor") or ""))
            mine_tenant, mine_guarantor = candidate_docs.texts(user)
            if mode == "merge":
                tenant = merge_list(mine_tenant, tenant or candidate_docs.DEFAULT_TENANT)
                guarantor = merge_list(mine_guarantor, guarantor or candidate_docs.DEFAULT_GUARANTOR)
            candidate_docs.save(user, tenant or candidate_docs.DEFAULT_TENANT,
                                guarantor or candidate_docs.DEFAULT_GUARANTOR)
        else:
            kind = part.removeprefix("letters:")
            theirs = _dict((payload.get("letters") or {}).get(kind))
            letters = dict(prefs.get("letters") or {})
            letters[kind] = theirs if mode == "replace" else merge_letter(letters.get(kind) or {}, theirs)
            prefs["letters"] = letters
    user_templates.store(user, prefs)
    session.add(user)
    session.delete(row)
    session.commit()
    return [part_label(part) for part in chosen]


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _items(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _append(mine: list[dict], theirs: list[dict], by: str, prefix: str, most: int) -> list[dict]:
    """Mine, then theirs whose ``by`` (label, text) I do not have; a key already used is renewed."""
    result = [dict(item) for item in mine]
    seen, keys = {item.get(by) for item in result}, {item.get("key") for item in result}
    for item in theirs:
        if not item.get(by) or item.get(by) in seen or len(result) >= most:
            continue
        item = dict(item)
        if item.get("key") in keys:
            item["key"] = prefix + user_templates._key(str(item[by]))[1:]
        seen.add(item[by])
        keys.add(item["key"])
        result.append(item)
    return result


def merge_lease(mine: dict, theirs: dict) -> dict:
    """Their own suggestions and clauses added to mine; my other settings unchanged."""
    result = dict(mine)
    suggest = {key: dict(value) for key, value in (mine.get("suggest") or {}).items()}
    for key, change in _dict(theirs.get("suggest")).items():
        if key not in lease_doc.SUGGESTIONS:
            continue
        builtin = lease_doc.SUGGESTIONS[key][1]
        current = suggest.setdefault(key, {})
        added = list(current.get("add") or [])
        for value in _dict(change).get("add") or []:
            if isinstance(value, str) and value not in added and value not in builtin and \
                    len(added) < user_templates.MAX_ADDED:
                added.append(value)
        if added:
            current["add"] = added
        if not current:
            suggest.pop(key)
    if suggest:
        result["suggest"] = suggest
    own = _append(_items(mine.get("own")), _items(theirs.get("own")), "label", "o", user_templates.MAX_OWN_CLAUSES)
    if own:
        result["own"] = own
    return result


def merge_letter(mine: dict, theirs: dict) -> dict:
    """Their own choices, options and phrases added to mine, their message if I have none; my
    defaults, hidden and renamed choices unchanged."""
    result = dict(mine)
    extra = {key: list(items) for key, items in (mine.get("extra") or {}).items()}
    for key, items in _dict(theirs.get("extra")).items():
        merged = _append(extra.get(key, []), _items(items), "label", "x", user_templates.MAX_EXTRA)
        if merged:
            extra[key] = merged
    if extra:
        result["extra"] = extra
    custom = _append(_items(mine.get("custom")), _items(theirs.get("custom")), "label", "c", user_templates.MAX_CUSTOM)
    if custom:
        result["custom"] = custom
    phrases = _append(_items(mine.get("phrases")), _items(theirs.get("phrases")), "text", "u",
                      user_templates.MAX_PHRASES)
    if phrases:
        result["phrases"] = phrases
    if not (mine.get("text") or {}).get("body") and _dict(theirs.get("text")).get("body"):
        result["text"] = dict(theirs["text"])
    return result


def merge_list(mine: str, theirs: str) -> str:
    """The documents asked: their lines added under the section of the same title, their other
    sections added at the end."""
    sections: dict[str, list[str]] = {}
    for text in (mine, theirs):
        title = ""
        for line in candidate_docs.clean(text).split("\n"):
            if not line:
                continue
            if line.startswith("# "):
                title = line
                sections.setdefault(title, [])
                continue
            lines = sections.setdefault(title, [])
            if line not in lines:
                lines.append(line)
    return "\n".join(line for title, lines in sections.items() for line in ([title] if title else []) + lines)

"""Weekly summary by e-mail: unpaid rents, late deadlines and those of the coming week.

A user who ticks it in « Mes réglages » gets it on Monday morning (after ``NOTIFY_HOUR``), sent
from their own mail account to their profile address, so no server-wide SMTP is needed. Nothing is
sent on a week with nothing to say. The daily phone notification (services/push.py) stays as it is.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlmodel import Session, select

from app.models import User
from app.services.formatting import s

logger = logging.getLogger(__name__)

STATUS_FILE = "notify-status.json"  # shared with services/push.py
WEEK_DAYS = 7
SHOWN = 15  # lines per section, then « … et N autre(s) »


def _euros(cents: int) -> str:
    return f"{cents / 100:,.2f}".replace(",", "\u202f").replace(".", ",") + " €"


def _lines(entries: list[str]) -> list[str]:
    lines = entries[:SHOWN]
    if len(entries) > SHOWN:
        lines.append(f"… et {len(entries) - SHOWN} autre{s(len(entries) - SHOWN)}")
    return lines


def weekly(session: Session, user: User, today: date) -> tuple[str, str] | None:
    """Subject and text of the summary, or None when there is nothing to report."""
    from app.services import agenda, rent
    from app.services.properties import list_user_properties

    properties = [item for item in list_user_properties(session, user.id) if not item.archived]
    unpaid = rent.overdue_rents(session, [item.id for item in properties], today)
    items = agenda.upcoming(session, properties, today, horizon_days=WEEK_DAYS, reply_days=agenda.reply_days(user))
    late = [item for item in items if item.get("overdue")]
    week = [item for item in items if not item.get("overdue") and item["date"] <= today + timedelta(days=WEEK_DAYS)]
    if not (unpaid or late or week):
        return None
    parts = []
    if unpaid:
        parts.append(f"{len(unpaid)} loyer{'s' if len(unpaid) > 1 else ''} non reçu{'s' if len(unpaid) > 1 else ''}")
    if late:
        parts.append(f"{len(late)} en retard")
    if week:
        parts.append(f"{len(week)} cette semaine")
    subject = "Récapitulatif de la semaine : " + ", ".join(parts)
    body = [f"Bonjour {user.first_name or user.name},", ""]
    if unpaid:
        body += [f"Loyers non reçus ({_euros(sum(alert['amount_cents'] for alert in unpaid))} en tout) :"]
        body += _lines([f"• {alert['property_name']} — {alert['tenant_name']}, {alert['month_label']} : "
                        f"{_euros(alert['amount_cents'])}{' restant' if alert['partial'] else ''}, "
                        f"{alert['days_late']} jour{'s' if alert['days_late'] > 1 else ''} de retard"
                        for alert in unpaid])
        body.append("")
    if late:
        body += ["Échéances en retard :"]
        body += _lines([f"• {item['date'].strftime('%d/%m/%Y')} — {item['title']} ({item['property_name']})" for item in late])
        body.append("")
    if week:
        body += ["Cette semaine :"]
        body += _lines([f"• {item['date'].strftime('%d/%m')} — {item['title']} ({item['property_name']})" for item in week])
        body.append("")
    body += ["Le détail est dans l’agenda de l’application.", "",
             "Pour ne plus recevoir ce récapitulatif : « Mes réglages » › Notifications."]
    return subject, "\n".join(body)


def send(session: Session, user: User, today: date, smtp_factory=None) -> bool:
    """Send the summary now to the user's own address. False when there is nothing to report."""
    if not user.email:
        raise ValueError("Indiquez votre adresse e-mail dans « Mon profil ».")
    message = weekly(session, user, today)
    if message is None:
        return False
    from app.services import mailer

    mailer.send_as_user(session, user, [user.email], message[0], message[1], smtp_factory=smtp_factory)
    return True


def _status(data_dir: Path) -> dict:
    try:
        return json.loads((Path(data_dir) / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def send_weekly(session: Session, config, now: datetime | None = None, smtp_factory=None) -> int:
    """On Monday after NOTIFY_HOUR, once: the summary to every user who asked for it."""
    now = now or datetime.now()
    status = _status(config.data_dir)
    if (config.notify_hour < 0 or now.weekday() != 0 or now.hour < config.notify_hour
            or status.get("weekly") == now.date().isoformat()):
        return 0
    sent = 0
    for user in session.exec(select(User).where(User.weekly_digest.is_(True), User.email.is_not(None))).all():
        try:
            sent += send(session, user, now.date(), smtp_factory)
        except Exception:  # noqa: BLE001 — one mailbox down must not stop the others
            logger.exception("weekly summary to user %s failed", user.id)
    status = _status(config.data_dir)  # the daily push may have written it meanwhile
    status["weekly"] = now.date().isoformat()
    (Path(config.data_dir) / STATUS_FILE).write_text(json.dumps(status), encoding="utf-8")
    return sent

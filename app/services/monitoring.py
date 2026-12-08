"""Supervision: a few checks that say whether the installation is healthy, shown on « État du
service » and in ``/health``, and alerts (notification and e-mail to every user) when a check
starts failing or is fixed. Checked every hour; the last state is kept in
``DATA_DIR/monitoring.json`` so an alert is sent once, not every hour.
"""

from __future__ import annotations

import json
import logging
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlmodel import Session, select

from app.models import CalendarAccount, MailAccount, User
from app.services import backups, mailer, push
from app.services.formatting import s

logger = logging.getLogger(__name__)

STATE_FILE = "monitoring.json"
MIN_FREE_BYTES = 1024**3  # 1 Gio
MIN_FREE_RATIO = 0.05


def _check(key: str, label: str, ok: bool | None, detail: str) -> dict:
    """``ok``: True (fine), False (problem, alerts), None (not set up, no alert)."""
    return {"key": key, "label": label, "ok": ok, "detail": detail}


def checks(session: Session, config, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    results = []

    usage = shutil.disk_usage(config.data_dir)
    low = usage.free < MIN_FREE_BYTES or usage.free < usage.total * MIN_FREE_RATIO
    results.append(_check(
        "disk", "Espace disque", not low,
        f"{usage.free / 1024**3:.1f} Go libres sur {usage.total / 1024**3:.0f} Go",
    ))

    if config.backup_dir is None:
        results.append(_check("backup", "Sauvegardes", None, "Non configurées (APP_BACKUP_DIR)"))
    else:
        status = backups.read_status(config.data_dir)
        last = status.get("last_success")
        last_at = datetime.fromisoformat(last) if last else None
        if status.get("last_error") and (not last_at or status.get("last_error_at", "") > last):
            results.append(_check("backup", "Sauvegardes", False, f"Échec : {status['last_error']}"))
        elif config.backup_hour >= 0 and (last_at is None or now - last_at > timedelta(hours=48)):
            results.append(_check("backup", "Sauvegardes", False, "Aucune sauvegarde réussie depuis plus de 2 jours"))
        else:
            when = last_at.astimezone().strftime("%d/%m/%Y %H:%M") if last_at else "jamais"
            results.append(_check("backup", "Sauvegardes", True, f"Dernière réussie : {when}"))

    mail_errors = session.exec(select(MailAccount.label).where(MailAccount.last_error.is_not(None))).all()
    mail_total = len(session.exec(select(MailAccount.id)).all())
    results.append(_check(
        "mail", "Synchronisation des e-mails",
        None if not mail_total else not mail_errors,
        f"En erreur : {', '.join(mail_errors)}" if mail_errors else f"{mail_total} compte{s(mail_total)}" if mail_total else "Aucun compte",
    ))

    calendar_errors = session.exec(select(CalendarAccount.id).where(CalendarAccount.last_error.is_not(None))).all()
    calendar_total = len(session.exec(select(CalendarAccount.id)).all())
    results.append(_check(
        "calendar", "Agenda Nextcloud",
        None if not calendar_total else not calendar_errors,
        f"{len(calendar_errors)} agenda{s(len(calendar_errors))} en erreur" if calendar_errors else f"{calendar_total} agenda{s(calendar_total)}" if calendar_total else "Aucun agenda",
    ))
    return results


def summary(results: list[dict]) -> str:
    return "problem" if any(item["ok"] is False for item in results) else "ok"


# ------------------------------------------------------------------- alerts


def _read_state(data_dir: Path) -> dict:
    try:
        return json.loads((Path(data_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def alert(session: Session, config, title: str, body: str, opener=None, smtp_factory=None) -> None:
    """To every user: a notification on their devices, and an e-mail to their own address."""
    for user in session.exec(select(User)).all():
        try:
            push.notify_user(session, config, user.id, title, body, "/status", opener)
        except Exception:
            logger.exception("alert notification failed")
        account = mailer.user_account(session, user.id)
        if account is not None:
            try:
                mailer.send_as_user(session, user, [account.username], f"[Gestion immobilière] {title}",
                                    body + "\n\nDétails : page « État du service ».",
                                    timeout=config.mail_timeout_sec, smtp_factory=smtp_factory)
            except ValueError as exc:
                logger.warning("alert e-mail failed: %s", exc)


def run(session: Session, config, opener=None, smtp_factory=None) -> list[dict]:
    """Check, then alert on what changed since the previous run."""
    results = checks(session, config)
    state = _read_state(config.data_dir)
    failing = {item["key"]: item for item in results if item["ok"] is False}
    previous = set(state.get("failing", []))
    started = [item for key, item in failing.items() if key not in previous]
    fixed = [key for key in previous if key not in failing]
    if started:
        alert(session, config, "Problème sur le serveur",
              "\n".join(f"{item['label']} : {item['detail']}" for item in started), opener, smtp_factory)
    labels = {item["key"]: item["label"] for item in results}
    if fixed:
        alert(session, config, "Problème résolu",
              "\n".join(f"{labels.get(key, key)} : de nouveau normal" for key in fixed), opener, smtp_factory)
    (Path(config.data_dir) / STATE_FILE).write_text(
        json.dumps({"failing": sorted(failing), "checked_at": datetime.now(timezone.utc).isoformat()}),
        encoding="utf-8",
    )
    return results


_stop: threading.Event | None = None
_thread: threading.Thread | None = None


def start_monitoring(engine, config) -> None:
    global _stop, _thread
    if _thread is not None and _thread.is_alive():
        return
    _stop = threading.Event()
    stop = _stop

    def loop() -> None:
        while not stop.wait(3600):
            try:
                with Session(engine) as session:
                    run(session, config)
            except Exception:
                logger.exception("monitoring failed")

    _thread = threading.Thread(target=loop, name="monitoring", daemon=True)
    _thread.start()


def stop_monitoring() -> None:
    global _stop, _thread
    if _stop is not None:
        _stop.set()
    if _thread is not None:
        _thread.join(timeout=2)
    _stop = _thread = None

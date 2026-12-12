"""Demo mode (``DEMO_MODE=1``): fictitious data, nothing leaves the server, one click to start over.

The data folder is restored from a pristine copy, ``<data dir>.pristine`` next to it, made by
``seed`` below (run by ``scripts/demo.py`` or by the main application, see demo_host.py). The restore happens when the server starts and when a
visitor clicks « Réinitialiser la démo »: the database is copied with SQLite's backup API (safe
while the server holds connections), files are copied over.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import date
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

OFFLINE = ("Mode démo : rien ne quitte la démo (ni e-mail, ni synchronisation, ni notification). "
           "Sur votre propre installation, cette action fonctionne normalement.")
NO_PASSWORD = "Mode démo : les mots de passe et clés d’accès ne peuvent pas être modifiés."
NO_UPDATE = "Mode démo : la mise à jour depuis l’interface est désactivée."
SEEDED_MARK = ".demo-seeded"
_lock = threading.Lock()


ROOT = Path(__file__).resolve().parents[2]  # the folder holding the ``app`` package
# Only these variables of the parent process reach the demo: nothing that points at real data or
# holds a secret (passphrases, mail passwords given by variable…).
INHERITED = ("PATH", "HOME", "LANG", "LANGUAGE", "TZ", "VIRTUAL_ENV", "PYTHONPATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")
DEMO_ENV = {
    "DEMO_MODE": "1", "DEMO_ENABLED": "0", "ADMIN_USERNAME": "Claire", "APP_SELF_UPDATE": "0",
    "APP_UPDATE_CHECK_SEC": "0", "LIBRARY_SCAN_ON_STARTUP": "0", "MAIL_SYNC_INTERVAL_MIN": "0",
    "CALDAV_SYNC_INTERVAL_MIN": "0", "BACKUP_HOUR": "-1", "NOTIFY_HOUR": "-1", "APP_MAX_UPLOAD_SIZE_MB": "20",
}


def demo_env(data: Path) -> dict[str, str]:
    """The environment of the demo's processes: its own data folder, demo settings, nothing else."""
    env = {key: value for key, value in os.environ.items() if key in INHERITED or key.startswith("LC_")}
    env.update(DEMO_ENV, APP_DATA_DIR=str(data), PYTHONUNBUFFERED="1")
    return env


def needs_seed(root: Path, today: date | None = None) -> bool:
    """No pristine copy yet, or one made in an earlier month (its dates would look old)."""
    pristine = root / "data.pristine"
    mark = pristine / SEEDED_MARK
    if not (pristine / "app.db").is_file() or not mark.is_file():
        return True
    return mark.read_text(encoding="utf-8").strip()[:7] != (today or date.today()).isoformat()[:7]


def seed(root: Path, today: date | None = None, nice: bool = False) -> None:
    """Build the demo data in ``root/data`` (through the application, in a separate process),
    then keep a pristine copy in ``root/data.pristine``."""
    today = today or date.today()
    data, pristine = root / "data", root / "data.pristine"
    for path in (data, pristine, root / "data-calls", root / "data.pristine.tmp"):
        shutil.rmtree(path, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-m", "app.demo_seed"]
    if nice and os.name == "posix":
        command = ["nice", "-n", "15", *command]
    subprocess.run(command, cwd=ROOT, env=demo_env(data), check=True, timeout=900,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    staging = root / "data.pristine.tmp"
    shutil.copytree(data, staging, ignore=shutil.ignore_patterns("tmp"))
    (staging / SEEDED_MARK).write_text(today.isoformat(), encoding="utf-8")
    staging.rename(pristine)  # complete or absent, never half copied


def active(config=None) -> bool:
    return bool(getattr(config or settings, "demo_mode", False))


def pristine_dir(config=None) -> Path:
    data_dir = (config or settings).data_dir
    return data_dir.parent / f"{data_dir.name}.pristine"


def can_reset(config=None) -> bool:
    return active(config) and (pristine_dir(config) / "app.db").is_file()


def seeded_on(config=None) -> str | None:
    """The day the pristine data was made (ISO), shown on the tour page."""
    mark = pristine_dir(config) / SEEDED_MARK
    return mark.read_text(encoding="utf-8").strip() if mark.is_file() else None


def _copy_database(source: Path, target: Path) -> None:
    src = sqlite3.connect(source)
    dst = sqlite3.connect(target, timeout=30)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def restore(config=None) -> bool:
    """Put the pristine demo data back. Returns False when there is nothing to restore."""
    config = config or settings
    pristine = pristine_dir(config)
    if not can_reset(config):
        return False
    data_dir = config.data_dir
    keep = {"app.db", "app.db-wal", "app.db-shm", "tmp", SEEDED_MARK}
    with _lock:
        _copy_database(pristine / "app.db", data_dir / "app.db")
        for entry in data_dir.iterdir():
            if entry.name in keep:
                continue
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        for entry in pristine.iterdir():
            if entry.name in keep:
                continue
            if entry.is_dir():
                shutil.copytree(entry, data_dir / entry.name, dirs_exist_ok=True)
            else:
                shutil.copy2(entry, data_dir / entry.name)
    from app.db import engine
    from app.services.text_index import initialize_text_index

    initialize_text_index(engine, config.fts_enabled)  # in case the copy predates the search index
    logger.info("demo data restored from %s", pristine)
    return True


# ---------------------------------------------------------------- guided tour

def _extras(config=None) -> dict:
    path = (config or settings).data_dir / "demo.json"
    try:
        import json

        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tour(session) -> list[dict]:
    """The guided tour: chapters of steps, each a page of the demo and what to look at there.
    Links are found from the demo's names, so a step whose page is gone (deleted by a visitor)
    is left out rather than leading to an error."""
    from datetime import date

    from sqlmodel import select

    from app.models import Candidate, Contact, Inspection, Listing, LoanApplication, Property, Tenant

    props = {row.name: row.id for row in session.exec(select(Property)).all()}
    tenants = {row.name: (row.id, row.property_id) for row in session.exec(select(Tenant)).all()}
    contacts = {row.display_name: row.id for row in session.exec(select(Contact)).all()}

    def first(model, property_name: str):
        pid = props.get(property_name)
        if pid is None:
            return None
        return session.exec(select(model.id).where(model.property_id == pid).order_by(model.id)).first()

    studio, t3, house = props.get("Studio Capitole"), props.get("T3 Saint-Cyprien"), props.get("Maison Balma")
    parking, carmes = props.get("Parking Jean Jaurès"), props.get("T2 Carmes")
    inspection, listing, loan = first(Inspection, "Studio Capitole"), first(Listing, "Studio Capitole"), first(LoanApplication, "Maison Balma")
    hugo = tenants.get("Hugo Petit")
    candidates = first(Candidate, "Studio Capitole")
    token = _extras().get("portal_token")
    year = date.today().year

    def at(base, suffix=""):
        return f"/properties/{base}{suffix}" if base else None

    chapters = [
        ("Vue d’ensemble", [
            ("Le tableau de bord", "/", "Cinq biens fictifs à Toulouse. Le tableau de bord signale le loyer en retard "
             "du T3 Saint-Cyprien, les échéances proches et ce qui reste à faire."),
            ("La recherche dans les documents", "/search?query=chauffe-eau",
             "Le texte des PDF est indexé : « chauffe-eau » retrouve la facture du plombier. Essayez aussi "
             "Ctrl K (ou /) depuis n’importe quelle page pour sauter vers un bien, un contact ou une page."),
            ("L’agenda", "/agenda", "Échéances des baux, entretiens, diagnostics et tâches au même endroit, "
             "exportables vers un agenda (fichier .ics ou Nextcloud)."),
        ]),
        ("Un bien de A à Z : le Studio Capitole", [
            ("La fiche du bien", at(studio), "Aperçu, locataire en place, tâches et échanges. Les onglets en haut "
             "mènent à tout ce qui concerne ce bien."),
            ("Les documents classés", at(studio, "/documents"), "Bail, factures, diagnostics, assurance, impôts : "
             "rangés par dossier, avec date, fournisseur et montant."),
            ("L’inventaire du meublé", at(studio, "/inventory"), "Pièce par pièce, avec état, prix d’achat et photos."),
            ("L’état des lieux d’entrée", at(studio, f"/inspections/{inspection}") if inspection else None,
             "Rempli sur tablette, finalisé et verrouillé : compteurs, clés, personnes présentes, PDF à signer."),
            ("La fiche d’urgence", at(studio, "/emergency"), "Codes, coupure d’eau, syndic : la page à ouvrir "
             "quand un locataire appelle un dimanche soir."),
        ]),
        ("Relouer un logement", [
            ("Les candidats", at(studio, "/candidates") if candidates else None,
             "Trois dossiers, dont Inès avec sa garante : revenus cumulés, taux d’effort et pièces reçues."),
            ("L’annonce en ligne", at(studio, f"/listings/{listing}/publish") if listing else None,
             "Texte généré à partir de la fiche du bien, prêt à copier sur un site d’annonces."),
            ("Les courriers", "/letters", "Proposition de visite en brouillon, refus déjà envoyé : des modèles "
             "personnalisés pour chaque candidat ou locataire."),
        ]),
        ("La vie du bail", [
            ("Le loyer en retard", at(t3, "/finances"), "Hugo Petit n’a pas payé le mois dernier : relance "
             "amiable ou mise en demeure en PDF, quittances pour les mois payés."),
            ("La colocation", at(t3), "Hugo partage le T3 avec Camille Roux, chacun pour moitié du loyer."),
            ("La régularisation des charges", at(hugo[1], f"/tenants/{hugo[0]}/charges/{year}") if hugo else None,
             "Provisions versées contre charges réelles : le décompte se calcule et s’imprime."),
            ("La révision du loyer", at(studio), "Révision IRL de Léa Martin au 1er décembre, avec la lettre à "
             "lui envoyer (onglet Aperçu, partie locataire)."),
            ("L’espace locataire", f"/locataire/{token}" if token else None,
             "Ce que voit Léa avec son lien personnel : quittances, documents, et un formulaire de signalement "
             "(sa poignée de fenêtre est devenue une tâche)."),
            ("Le parking et ses badges", at(parking), "Un parking loué seul : badges et télécommande remis, "
             "caution du badge."),
        ]),
        ("L’argent", [
            ("Les finances", "/finances", "Loyers encaissés, dépenses par catégorie, rendement et cash-flow de "
             "chaque bien, export CSV."),
            ("Le rapprochement bancaire", "/finances/bank", "Importez le relevé d’exemple (lien plus bas sur la "
             "page de la visite) : chaque virement est rapproché du bon loyer."),
            ("La déclaration de revenus", "/finances/tax", "Les montants à reporter sur la déclaration des "
             "revenus fonciers, prêts et intérêts compris."),
            ("Le prêt de la Maison Balma", at(house, f"/applications/{loan}") if loan else None,
             "Un prêt accepté avec son tableau d’amortissement et les intérêts de l’année."),
            ("Les locations courtes", at(carmes, "/bookings"), "Le T2 Carmes loué à la nuit : calendrier des "
             "séjours, plateformes, commissions et taxe de séjour."),
        ]),
        ("Organisation et entretien", [
            ("Les contacts et échanges", f"/contacts/{contacts['Plomberie Martin']}" if "Plomberie Martin" in contacts else "/contacts",
             "Appels, e-mails, courriers et visites, rattachés au bien concerné."),
            ("L’entretien et les sinistres", at(house, "/maintenance"), "Chaudière et ramonage à échéance, "
             "contrats d’entretien ; les sinistres sont dans l’onglet du même nom."),
            ("Le partage avec un associé", at(t3, "/sharing"), "Julien gère le T3 et consulte la Maison Balma. "
             "Changez d’utilisateur en bas du menu pour voir l’application avec ses droits."),
            ("Sauvegardes et export", "/settings/backups", "Sauvegarde chiffrée, export complet de vos données, "
             "restauration."),
        ]),
    ]
    result, number = [], 0
    for title, steps in chapters:
        kept = []
        for name, href, text in steps:
            if href:
                number += 1
                kept.append({"number": number, "title": name, "href": href, "text": text})
        if kept:
            result.append({"title": title, "steps": kept})
    return result


def sample_statement(session) -> bytes:
    """A bank statement (CSV, as banks export them) whose credits match the demo's rents:
    the T3's late rent among them, so the reconciliation has something to find."""
    from datetime import date, timedelta

    from sqlmodel import select

    from app.models import Tenant

    today = date.today()
    lines = ["Date;Libellé;Montant"]
    rows = [("Hugo Petit", today - timedelta(days=2), "VIR SEPA HUGO PETIT LOYER")]
    rows += [(name, today.replace(day=1) + timedelta(days=3), f"VIR {name.upper()} LOYER")
             for name in ("Léa Martin", "Famille Durand", "Marc Durand")]
    tenants = {row.name: row for row in session.exec(select(Tenant)).all()}
    for name, day, label in rows:
        tenant = tenants.get(name)
        if tenant is None:
            continue
        cents = tenant.rent_cents + tenant.charges_cents
        lines.append(f"{day:%d/%m/%Y};{label};{cents // 100},{cents % 100:02d}")
    lines.append(f"{today - timedelta(days=4):%d/%m/%Y};PRLV MAIF ASSURANCE;-12,08")
    lines.append(f"{today - timedelta(days=9):%d/%m/%Y};CB LEROY MERLIN TOULOUSE;-64,90")
    return ("\n".join(lines) + "\n").encode("utf-8")

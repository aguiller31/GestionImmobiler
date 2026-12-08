"""Start the application in demo mode, with its fictitious data.

    python -m scripts.demo                 # http://127.0.0.1:8000
    python -m scripts.demo --host 0.0.0.0 --port 8080
    python -m scripts.demo --fresh         # rebuild the data first

The data lives in ``demo-data/`` (ignored by git), never in your own data folder: ``data/`` is the
demo's working copy, ``data.pristine/`` the copy made right after seeding. The server restores the
pristine copy at every start and when a visitor clicks « Réinitialiser la démo ». The data is
rebuilt when it is missing, when ``--fresh`` is given, or when it was made in an earlier month
(dates are relative to the day of seeding, so it keeps looking current).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEEDED_MARK = ".demo-seeded"  # same name as app.services.demo.SEEDED_MARK

# The demo must not reach anything of a real installation: these would point it elsewhere.
FOREIGN = ("APP_LIBRARY_DIR", "APP_TMP_DIR", "APP_BACKUP_DIR", "CALL_IMPORT_DIR", "APP_BACKUP_PASSPHRASE")
DEMO_ENV = {
    "DEMO_MODE": "1", "ADMIN_USERNAME": "Claire", "APP_SELF_UPDATE": "0", "APP_UPDATE_CHECK_SEC": "0",
    "LIBRARY_SCAN_ON_STARTUP": "0", "MAIL_SYNC_INTERVAL_MIN": "0", "CALDAV_SYNC_INTERVAL_MIN": "0",
    "BACKUP_HOUR": "-1", "NOTIFY_HOUR": "-1",
}


def demo_env(data: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in FOREIGN}
    env.update(DEMO_ENV, APP_DATA_DIR=str(data))
    return env


def needs_seed(pristine: Path, today: date) -> bool:
    mark = pristine / SEEDED_MARK
    if not (pristine / "app.db").is_file() or not mark.is_file():
        return True
    return mark.read_text(encoding="utf-8").strip()[:7] != today.isoformat()[:7]


def seed(root: Path, today: date) -> None:
    data, pristine = root / "data", root / "data.pristine"
    for path in (data, pristine, root / "data-calls"):
        shutil.rmtree(path, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    print("Création des données de démo…", flush=True)
    subprocess.run([sys.executable, "-m", "scripts.demo_seed"], cwd=ROOT, env=demo_env(data), check=True)
    shutil.copytree(data, pristine, ignore=shutil.ignore_patterns("tmp"))
    (pristine / SEEDED_MARK).write_text(today.isoformat(), encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Lance l’application en mode démo, avec des données fictives.")
    parser.add_argument("--dir", default=str(ROOT / "demo-data"), help="dossier des données de démo (demo-data/)")
    parser.add_argument("--host", default="127.0.0.1", help="adresse d’écoute (0.0.0.0 pour le réseau local)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--fresh", action="store_true", help="recréer les données avant de démarrer")
    parser.add_argument("--seed-only", action="store_true", help="créer les données sans démarrer le serveur")
    args = parser.parse_args(argv)

    root = Path(args.dir).expanduser().resolve()
    today = date.today()
    if args.fresh or needs_seed(root / "data.pristine", today):
        seed(root, today)
    if args.seed_only:
        print(f"Données de démo prêtes dans {root}")
        return
    os.environ.clear()
    os.environ.update(demo_env(root / "data"))
    print(f"Démo : http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}/demo", flush=True)
    sys.path.insert(0, str(ROOT))
    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=args.port, proxy_headers=True)


if __name__ == "__main__":
    main()

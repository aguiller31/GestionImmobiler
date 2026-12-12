"""Start the application in demo mode, with its fictitious data, on its own.

    python -m scripts.demo                 # http://127.0.0.1:8000/demo
    python -m scripts.demo --host 0.0.0.0 --port 8080
    python -m scripts.demo --fresh         # rebuild the data first

The main application already offers the demo from its sign-in page (« Découvrir la démo »,
DEMO_ENABLED): this script is for a machine that only shows the demo. The data lives in
``demo-data/`` (ignored by git): ``data/`` is the working copy, ``data.pristine/`` the copy made
right after seeding, restored at every start and by « Réinitialiser la démo ». The data is rebuilt
when it is missing, with ``--fresh``, or when it was made in an earlier month.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Lance l’application en mode démo, avec des données fictives.")
    parser.add_argument("--dir", default=str(ROOT / "demo-data"), help="dossier des données de démo (demo-data/)")
    parser.add_argument("--host", default="127.0.0.1", help="adresse d’écoute (0.0.0.0 pour le réseau local)")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--fresh", action="store_true", help="recréer les données avant de démarrer")
    parser.add_argument("--seed-only", action="store_true", help="créer les données sans démarrer le serveur")
    args = parser.parse_args(argv)

    root = Path(args.dir).expanduser().resolve()
    # Read the demo service without loading the user's settings (APP_DATA_DIR may be their real data).
    os.environ["APP_DATA_DIR"] = str(root / "data")
    for name in ("APP_LIBRARY_DIR", "APP_TMP_DIR", "APP_BACKUP_DIR", "CALL_IMPORT_DIR"):
        os.environ.pop(name, None)
    from app.services import demo

    if args.fresh or demo.needs_seed(root):
        print("Création des données de démo…", flush=True)
        demo.seed(root)
    if args.seed_only:
        print(f"Données de démo prêtes dans {root}")
        return
    os.environ.clear()
    os.environ.update(demo.demo_env(root / "data"))
    print(f"Démo : http://{'localhost' if args.host in ('127.0.0.1', '0.0.0.0') else args.host}:{args.port}/demo", flush=True)
    import uvicorn

    uvicorn.run("app.main:app", host=args.host, port=args.port, proxy_headers=True)


if __name__ == "__main__":
    main()

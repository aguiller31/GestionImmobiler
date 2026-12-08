# Installation and deployment

Three supported ways to run the application:

1. [Development](#development) on Windows (PowerShell) or Linux.
2. [Raspberry Pi with systemd](#raspberry-pi-systemd), the production target.
3. [Docker](#docker), on any amd64 or arm64 machine.

Requirements: Python 3.11 or newer (3.11 is the Raspberry Pi OS version; CI also runs 3.13),
about 150 MB of disk for the code and its dependencies, and enough disk for your documents.

## Development

### Windows (PowerShell)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
$env:APP_DATA_DIR = ".\data"
$env:MAIL_SYNC_INTERVAL_MIN = "0"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

### Linux or macOS

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
APP_DATA_DIR=./data MAIL_SYNC_INTERVAL_MIN=0 uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open <http://127.0.0.1:8000>. On a fresh database the dashboard asks for the first user's first
name, then shows the « Premiers pas » guide.

`requirements-dev.txt` adds the test tools (httpx, Playwright); production only needs
`requirements.txt`.

### Demo data

`promo/scripts/seed_demo.py` fills a separate data folder with fictitious properties, tenants, documents,
loans and exchanges, for screenshots and manual testing:

```bash
APP_DATA_DIR=promo/.demo-data python promo/scripts/seed_demo.py
APP_DATA_DIR=promo/.demo-data uvicorn app.main:app --port 8000
```

`promo/.demo-data` is ignored by git.

## Raspberry Pi (systemd)

The detailed French guide is [deploy/README-pi.md](../deploy/README-pi.md); the steps are:

```bash
sudo apt update
sudo apt install -y git python3 python3-venv
sudo mkdir -p /opt/gestion-locative /var/lib/gestion-locative
sudo chown -R pi:pi /opt/gestion-locative /var/lib/gestion-locative
git clone <repository URL> /opt/gestion-locative
cd /opt/gestion-locative
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

Edit `.env` (see the Raspberry Pi profile in [configuration.md](configuration.md#raspberry-pi-systemd)),
then install the service. Adjust `User=`/`Group=` in `deploy/gestion-locative.service` to the
account that owns the data:

```bash
sudo install -o root -g root -m 644 deploy/gestion-locative.service /etc/systemd/system/gestion-locative.service
sudo systemctl daemon-reload
sudo systemctl enable --now gestion-locative
```

The unit runs one Uvicorn worker with `MemoryMax=300M`, `Nice=10` and idle I/O priority, and
restarts on failure. Check `http://<pi address>:8080/health` and `/status`.

### Remote access

The application is meant for the home network. For access from outside, use a VPN rather than
exposing the port: [deploy/windows-client](../deploy/windows-client/LISEZ-MOI.md) is a
double-click package installing a WireGuard tunnel limited to the server and a desktop shortcut.
The WireGuard `.conf` is added by hand and is never committed.

## Docker

```bash
cp .env.example .env
mkdir -p data backups && sudo chown 1000:1000 data backups
docker compose up -d --build
```

The image (`python:3.11-slim`, amd64 or arm64) installs `requirements.txt` without pytest, runs as
user `app` (uid 1000), exposes port 8000, keeps data in `/data` and backups in `/backups`
(volumes), and has a health check on `/health`. `compose.yaml` caps memory at 256 MB (about 80 MB
used).

Upgrade with `git pull` then `docker compose up -d --build`. Migrations run at start-up.

## HTTPS

Browsers only install a progressive web app, run its service worker, use passkeys and receive push
notifications in a secure context: HTTPS, or `http://localhost`. On plain HTTP over the LAN the
application works but without those features.

Two options, detailed in French in [deploy/README-pi.md](../deploy/README-pi.md#https-et-installation-de-lapplication-pwa):

- **Behind a reverse proxy** (nginx, Caddy) already serving HTTPS: forward to the app and keep the
  original `Host` header (`proxy_set_header Host $host;`), required by the cross-site check and by
  passkeys. Set the proxy's body size limit (`client_max_body_size`) for multi-file uploads.
- **Uvicorn in HTTPS**: `deploy/creer-certificat-https.sh <host name> <IP>` creates a home
  certificate authority once and a server certificate; set `UVICORN_SSL_CERTFILE` and
  `UVICORN_SSL_KEYFILE` in `.env` and restart. Install only the authority certificate (`ca.crt`) on
  each device, never a key.

## Upgrading

1. Take a backup (« Sauvegarder maintenant », or `scripts/backup.py`).
2. Read [CHANGELOG.md](../CHANGELOG.md) for the release.
3. Update the code and dependencies:

   ```bash
   cd /opt/gestion-locative && git pull && . .venv/bin/activate && python -m pip install -r requirements.txt
   ```

4. Restart: `sudo systemctl restart gestion-locative` (or `docker compose up -d --build`).
   Pending migrations run once at start-up.
5. Check `/health` and `/status`.

With `APP_SELF_UPDATE=1`, the administrator can do steps 1, 3 and 4 from « Outils → Mise à jour »
(see [operations.md](operations.md#updating-from-the-interface)).

Rolling back to an older release is only safe by restoring the backup taken in step 1: migrations
add columns and tables that an older release does not know about.

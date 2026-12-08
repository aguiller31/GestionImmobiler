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

**From the sign-in page.** Once a password is set, the sign-in page offers « Découvrir la démo »
(`DEMO_ENABLED=1`, the default): anyone who can reach the sign-in page can look around with
fictitious data, without an account and without seeing yours. Nothing to start by hand:

- a minute after start-up, the application builds the demo data in the background in `DEMO_DIR`
  (by default `<data dir>/demo`, not included in backups), again each month so its dates stay
  current;
- the first visitor waits a few seconds while the demo server starts: a separate process on
  127.0.0.1, with its own data and none of your settings or secrets (only a few variables such as
  `PATH` and `LANG` are passed on). Its pages are served at the same address as the application,
  so no other port needs opening;
- « Quitter la démo » in the banner returns to the sign-in page; the demo's choices (its user,
  its cookies) are kept apart and never mix with your session;
- after `DEMO_IDLE_MIN` minutes (20) without a visit the process stops, and the next visit starts
  again from the original data.

On a Raspberry Pi the demo uses about 110 MB of memory while it runs (the application itself about
the same), within the 300 MB of the systemd unit below. Set `DEMO_ENABLED=0` to remove the button
and never build or start the demo.

**On its own.** To try the application without your own data, start it in demo mode:

```bash
python -m scripts.demo
```

Then open <http://localhost:8000/demo>. The first start builds the demo data (a few seconds, also
on a Raspberry Pi: only `requirements.txt` is needed). Claire Fabre, a fictitious landlord, manages
five lets in Toulouse: a furnished studio with its listing, candidates and a finalized check-in
report, a flat-share with an unpaid month, a house owned by an SCI with a loan, a parking space with
its badges, and a flat let by the night. A co-owner, Julien, shares two of them.

- **Guided tour.** `/demo` lists 26 steps in six chapters; « Commencer la visite » shows a bar at
  the top of every page with the explanation and the previous / next steps.
- **Nothing leaves the demo.** E-mails, mailbox reading, Nextcloud, notifications, webhooks and the
  self-update are refused with a message; passwords cannot be set (`DEMO_MODE=1`).
- **Start over.** « Réinitialiser » in the banner restores the data as it was built; every start
  of the server does too. The data is rebuilt each month so its dates stay current.

Options: `--host 0.0.0.0` to open it to the local network, `--port 8080`, `--fresh` to rebuild the
data now, `--seed-only` to build it without starting the server. Everything lives in
`demo-data/` (ignored by git), never in your own data folder: the launcher ignores `APP_DATA_DIR`,
`APP_LIBRARY_DIR`, `APP_BACKUP_DIR` and the other variables that point elsewhere.

The same data, without the demo mode, for screenshots: `APP_DATA_DIR=promo/.demo-data python -m app.demo_seed`.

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

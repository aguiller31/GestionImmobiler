"""Builds the demo dataset: a landlord, five properties and everything a year of management leaves.

Every change goes through the application itself (its routes, called in-process), so the data is
exactly what a real user would produce. No test dependency is needed: the small ASGI client below
replaces FastAPI's TestClient (httpx is not installed on the Raspberry Pi).

    APP_DATA_DIR=demo-data/data python -m scripts.demo_seed

The data directory must be empty (a sibling ``<name>-calls`` folder is used for the call
journal). ``scripts/demo.py`` runs it for you, then starts the server in demo mode. Every name,
address and number is fictitious; dates are relative to today, so the demo always looks current.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import secrets
import sqlite3
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlsplit

DATA_DIR = Path(os.environ.get("APP_DATA_DIR", "")).resolve()
if __name__ == "__main__":
    if not os.environ.get("APP_DATA_DIR"):
        sys.exit("Set APP_DATA_DIR to an empty folder (e.g. demo-data/data).")
    if DATA_DIR.exists() and any(DATA_DIR.iterdir()):
        sys.exit(f"{DATA_DIR} is not empty: delete it first.")
for _name, _value in [("ADMIN_USERNAME", "Claire"), ("LIBRARY_SCAN_ON_STARTUP", "0"), ("MAIL_SYNC_INTERVAL_MIN", "0"),
                      ("CALDAV_SYNC_INTERVAL_MIN", "0"), ("APP_UPDATE_CHECK_SEC", "0"), ("BACKUP_HOUR", "-1")]:
    os.environ.setdefault(_name, _value)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image, ImageDraw  # noqa: E402

TODAY = date.today()
YEAR = TODAY.year


# --------------------------------------------------------------------------- in-process client
class Response:
    def __init__(self, status: int, headers: list[tuple[bytes, bytes]], content: bytes):
        self.status_code = status
        self.raw_headers = [(k.decode("latin-1").lower(), v.decode("latin-1")) for k, v in headers]
        self.headers = dict(self.raw_headers)
        self.content = content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")


class Cookies(dict):
    def set(self, name: str, value: str) -> None:
        self[name] = value


class Client:
    """Just enough of an HTTP client to drive the application in-process: forms (repeated
    fields for lists), file uploads, cookies and redirects."""

    def __init__(self, app) -> None:
        self.app = app
        self.cookies = Cookies()
        self.loop = asyncio.new_event_loop()

    def __enter__(self) -> "Client":
        from app.db import initialize_database
        from app.services.tempfiles import use_temp_dir
        from app.config import settings

        use_temp_dir(settings.tmp_path)
        initialize_database()
        return self

    def __exit__(self, *exc) -> None:
        self.loop.close()

    def get(self, url: str, follow_redirects: bool = True) -> Response:
        return self.request("GET", url, follow_redirects=follow_redirects)

    def post(self, url: str, data: dict | None = None, files=None, follow_redirects: bool = True) -> Response:
        return self.request("POST", url, data=data, files=files, follow_redirects=follow_redirects)

    @staticmethod
    def _pairs(data: dict | None) -> list[tuple[str, str]]:
        pairs = []
        for key, value in (data or {}).items():
            for item in value if isinstance(value, (list, tuple)) else [value]:
                pairs.append((key, str(item)))
        return pairs

    def _body(self, data, files) -> tuple[bytes, str | None]:
        if files:
            boundary = secrets.token_hex(16)
            out = io.BytesIO()
            for key, value in self._pairs(data):
                out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode())
                out.write(value.encode("utf-8") + b"\r\n")
            items = files.items() if isinstance(files, dict) else files
            for key, (filename, content, ctype) in items:
                out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; '
                          f'filename="{quote(filename)}"; filename*=UTF-8\'\'{quote(filename)}\r\n'
                          f"Content-Type: {ctype}\r\n\r\n".encode())
                out.write(content + b"\r\n")
            out.write(f"--{boundary}--\r\n".encode())
            return out.getvalue(), f"multipart/form-data; boundary={boundary}"
        if data:
            return urlencode(self._pairs(data)).encode(), "application/x-www-form-urlencoded"
        return b"", None

    def request(self, method: str, url: str, data=None, files=None, follow_redirects: bool = True) -> Response:
        response = self.loop.run_until_complete(self._call(method, url, *self._body(data, files)))
        hops = 0
        while follow_redirects and response.status_code in (301, 302, 303, 307, 308) and hops < 10:
            response = self.loop.run_until_complete(self._call("GET", response.headers["location"], b"", None))
            hops += 1
        return response

    async def _call(self, method: str, url: str, body: bytes, ctype: str | None) -> Response:
        parts = urlsplit(url)
        headers = [(b"host", b"demo.local"), (b"content-length", str(len(body)).encode())]
        if ctype:
            headers.append((b"content-type", ctype.encode()))
        if self.cookies:
            headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in self.cookies.items()).encode("latin-1")))
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
                 "scheme": "http", "path": unquote(parts.path), "raw_path": parts.path.encode(),
                 "query_string": parts.query.encode(), "root_path": "", "headers": headers,
                 "client": ("127.0.0.1", 50000), "server": ("demo.local", 80)}
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                await asyncio.sleep(3600)
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        start: dict = {}
        chunks: list[bytes] = []

        async def send(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))

        await self.app(scope, receive, send)
        response = Response(start.get("status", 500), start.get("headers", []), b"".join(chunks))
        for name, value in response.raw_headers:
            if name == "set-cookie":
                cookie, _, attrs = value.partition(";")
                key, _, val = cookie.strip().partition("=")
                if val in ("", '""') or "max-age=0" in attrs.lower():
                    self.cookies.pop(key, None)
                else:
                    self.cookies[key] = val
        return response


# --------------------------------------------------------------------------- helpers
def check(response, what: str):
    if response.status_code >= 400:
        sys.exit(f"{what}: HTTP {response.status_code}\n{response.text[:800]}")
    return response


def db() -> sqlite3.Connection:
    return sqlite3.connect(DATA_DIR / "app.db")


def text_pdf(title: str, lines: list[str]) -> bytes:
    """A small but valid one-page PDF with real text (so the app can index it)."""
    esc = lambda s: s.encode("cp1252", "replace").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")  # noqa: E731
    stream = b"BT /F1 20 Tf 60 780 Td (" + esc(title) + b") Tj /F1 11 Tf"
    for line in lines:
        stream += b" 0 -22 Td (" + esc(line) + b") Tj"
    stream += b" ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return buffer.getvalue()


def facade(wall: str, shutters: str, floors: int = 2) -> Image.Image:
    """A stylized Toulouse brick facade, used as the cover photo of a property."""
    im = Image.new("RGB", (1600, 1200), "#d9e6f2")
    d = ImageDraw.Draw(im)
    d.rectangle((120, 200, 1480, 1200), fill=wall)
    for y in range(200, 1200, 28):
        off = 0 if (y // 28) % 2 else 40
        for x in range(120 + off, 1480, 80):
            d.rectangle((x + 2, y + 2, min(x + 78, 1480), y + 26), outline="#00000010", fill=None)
    d.rectangle((100, 170, 1500, 210), fill="#8f4a38")
    for y in [300, 620][:floors]:
        for x in [230, 620, 1010]:
            d.rectangle((x - 18, y - 18, x + 378, y + 258), fill="#e8d9cc")
            d.rectangle((x, y, x + 360, y + 240), fill="#24344f")
            d.rectangle((x + 172, y, x + 188, y + 240), fill="#e8d9cc")
            d.rectangle((x - 90, y, x - 22, y + 240), fill=shutters)
            d.rectangle((x + 382, y, x + 450, y + 240), fill=shutters)
    d.rectangle((640, 900, 960, 1200), fill="#e8d9cc")
    d.rectangle((660, 920, 940, 1200), fill=shutters)
    return im


def room(wall: str, floor: str, accent: str) -> Image.Image:
    """A simple flat illustration of a furnished room."""
    im = Image.new("RGB", (1600, 1200), wall)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 820, 1600, 1200), fill=floor)
    d.rectangle((1000, 180, 1420, 620), fill="#cfe0ef", outline="#ffffff", width=24)
    d.rounded_rectangle((180, 560, 900, 860), 40, fill=accent)
    d.rounded_rectangle((220, 470, 860, 620), 40, fill=accent)
    d.ellipse((1080, 760, 1380, 900), fill="#8f6a4e")
    d.rectangle((1220, 640, 1240, 780), fill="#5d4532")
    return im


# --------------------------------------------------------------------------- demo content
PROPERTIES = [
    {
        "property": {"name": "Studio Capitole", "kind": "apartment", "address": "12 rue du Taur, 31000 Toulouse",
                     "surface_m2": 28, "floor": "2", "purchase_price_eur": 118000, "purchase_date": "2019-07-03",
                     "lot": "14"},
        "tenant": {"name": "Léa Martin", "phone": "06 12 34 56 78", "email": "lea.martin@example.org",
                   "rent_eur": 520, "charges_eur": 40, "deposit_eur": 520, "lease_start": f"{YEAR - 1}-12-01"},
        "key_infos": [("Code d’entrée", "4721B"), ("Compteur Linky", "N° 21 45 789 012"),
                      ("Coupure d’eau", "Placard de l’entrée, à gauche"), ("Syndic", "Syndic Capitole, 05 61 00 00 00")],
        "cover": ("#c7735a", "#2b4c8c"),
    },
    {
        "property": {"name": "T3 Saint-Cyprien", "kind": "apartment", "address": "4 place Olivier, 31300 Toulouse",
                     "surface_m2": 64, "floor": "3"},
        "tenant": {"name": "Hugo Petit", "phone": "07 98 76 54 32", "email": "hugo.petit@example.org",
                   "rent_eur": 780, "charges_eur": 60, "deposit_eur": 780, "lease_start": f"{YEAR}-02-01"},
        "key_infos": [("Digicode", "2580"), ("Cave", "N° 7, clé sur le trousseau bleu")],
        "cover": ("#d08a6f", "#466e5a"),
    },
    {
        "property": {"name": "Maison Balma", "kind": "other", "address": "18 chemin des Vignes, 31130 Balma",
                     "surface_m2": 96},
        "tenant": {"name": "Famille Durand", "phone": "05 61 22 33 44", "email": "durand@example.org",
                   "rent_eur": 1150, "charges_eur": 0, "deposit_eur": 1150, "lease_start": f"{YEAR}-01-15"},
        "key_infos": [("Portail", "Télécommande x2 remises le 15/01"), ("Chaudière", "Saunier Duval, entretien en décembre")],
        "cover": ("#b9654c", "#7a5a3a"),
    },
]

CONTACTS = [
    {"kind": "organization", "display_name": "Plomberie Martin", "organization_name": "Plomberie Martin",
     "phone": "05 61 11 22 33", "email": "contact@plomberie-martin.example", "roles": [{"role": "contractor"}]},
    {"kind": "organization", "display_name": "Syndic Capitole", "organization_name": "Syndic Capitole",
     "phone": "05 61 00 00 00", "email": "gestion@syndic-capitole.example", "roles": [{"role": "syndic"}]},
    {"kind": "organization", "display_name": "Agence Garonne Immo", "organization_name": "Agence Garonne Immo",
     "phone": "05 34 55 66 77", "email": "location@garonne-immo.example", "roles": [{"role": "agency"}]},
    {"kind": "person", "display_name": "Léa Martin", "first_name": "Léa", "last_name": "Martin",
     "phone": "06 12 34 56 78", "email": "lea.martin@example.org", "roles": [{"role": "tenant"}]},
]

DOCUMENTS = [  # (file, folder, category, date, supplier, amount, title, lines)
    ("Bail Léa Martin.pdf", "Locataires et baux", "Bail & locataires", f"{YEAR - 1}-12-01", None, None,
     "Contrat de location", ["Bailleur : Claire", "Locataire : Léa Martin", "Loyer : 520 euros + 40 euros de charges"]),
    ("Facture chauffe-eau.pdf", "Travaux et factures", "Factures & travaux", f"{YEAR}-05-20", "Plomberie Martin", 850,
     "Facture n° 2026-118", ["Remplacement du chauffe-eau 100 L", "Main d'oeuvre et fournitures", "Total TTC : 850,00 euros"]),
    ("DPE 2024.pdf", "Diagnostics", "Diagnostics", "2024-09-10", "DiagSud", None,
     "Diagnostic de performance énergétique", ["Classe énergie : C", "Classe climat : C"]),
    ("Attestation PNO.pdf", "Assurance", "Assurance", f"{YEAR}-03-02", "MAIF", 145,
     "Attestation d'assurance propriétaire non occupant", ["Contrat 0451-22", "Période : année en cours"]),
    ("Avis taxe foncière.pdf", "Impôts", "Impôts", f"{YEAR}-09-01", "DGFiP", 612,
     "Avis de taxe foncière", ["Montant à payer : 612 euros", "Date limite : 15 octobre"]),
    ("PV assemblée générale.pdf", "PV d'AG", "Copropriété", f"{YEAR}-06-12", "Syndic Capitole", None,
     "Procès-verbal d'assemblée générale", ["Résolution 7 : ravalement de façade voté", "Début des travaux : printemps"]),
    ("Acte de vente.pdf", "Achat", "Acquisition", "2019-07-03", "Étude Dupuy", 118000,
     "Acte authentique de vente", ["Studio de 28 m2, lot 14", "Prix : 118 000 euros"]),
]

EXPENSES = [  # (property index, date, category, label, amount, company)
    (0, f"{YEAR}-02-12", "condo_fees", "Appel de fonds T1", "380", "Syndic Capitole"),
    (0, f"{YEAR}-05-20", "works", "Remplacement du chauffe-eau", "850", "Plomberie Martin"),
    (0, f"{YEAR}-09-15", "property_tax", "Taxe foncière", "612", ""),
    (0, f"{YEAR}-03-02", "insurance", "Assurance PNO", "145", "MAIF"),
    (1, f"{YEAR}-04-08", "works", "Peinture du séjour", "1200", "Atelier Garonne"),
    (2, f"{YEAR}-06-30", "property_tax", "Taxe foncière", "980", ""),
]

INVENTORY = [
    {"room": "Cuisine", "items": [
        {"label": "Réfrigérateur", "category": "appliance", "quantity": 1, "condition": "good", "brand_model": "Bosch KGN36",
         "purchase_price_eur": "549.00"},
        {"label": "Plaques induction", "category": "appliance", "quantity": 1, "condition": "good", "purchase_price_eur": "329.00"},
        {"label": "Assiettes plates", "category": "kitchenware", "quantity": 6, "condition": "worn"},
        {"label": "Verres", "category": "kitchenware", "quantity": 6, "condition": "good"}]},
    {"room": "Séjour", "items": [
        {"label": "Canapé 3 places", "category": "furniture", "quantity": 1, "condition": "new", "purchase_price_eur": "690.00"},
        {"label": "Table et 2 chaises", "category": "furniture", "quantity": 1, "condition": "good"},
        {"label": "Luminaire", "category": "decoration", "quantity": 2, "condition": "good"}]},
    {"room": "Chambre", "items": [
        {"label": "Lit 140 x 190", "category": "furniture", "quantity": 1, "condition": "good"},
        {"label": "Matelas", "category": "textile", "quantity": 1, "condition": "new"},
        {"label": "Rideaux occultants", "category": "textile", "quantity": 2, "condition": "good"}]},
]


# --------------------------------------------------------------------------- run
def import_bundle(client: Client, bundle: dict, property_id: int | None = None,
                  policy: str = "fill_empty_only") -> None:
    raw = json.dumps(bundle, ensure_ascii=False)
    form = {"raw_json": raw, "scope": "bundle", "policy": policy, "inventory_mode": "complete"}
    if property_id:
        form["property_id"] = str(property_id)
    preview = check(client.post("/imports/preview", data=form), "import preview")
    selected = sorted(set(re.findall(r'name="selected"[^>]*value="([^"]+)"', preview.text)
                          + re.findall(r'value="([^"]+)"[^>]*name="selected"', preview.text)))
    if not selected:
        sys.exit("import preview selected nothing:\n" + preview.text[:1500])
    check(client.post("/imports/apply", data={**form, "selected": selected}, follow_redirects=False), "import apply")


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    from app.main import app

    with Client(app) as client:
        check(client.post("/users", data={"name": "Claire"}, follow_redirects=False), "create user")
        user_id = db().execute("select id from users").fetchone()[0]
        client.cookies.set("current_user_id", str(user_id))
        check(client.post("/settings/account/address", data={"postal_address": "3 allée Jean Jaurès, 31000 Toulouse"},
                          follow_redirects=False), "landlord address")
        # A phone-calls folder turns on the call journal (calls are hidden without one).
        calls_dir = DATA_DIR.parent / f"{DATA_DIR.name}-calls"
        calls_dir.mkdir(exist_ok=True)
        check(client.post("/settings/account/calls", data={"call_import_dir": str(calls_dir)},
                          follow_redirects=False), "calls folder")

        for spec in PROPERTIES:
            tenant = spec["tenant"]
            bundle = {
                "schema": "gestion-locative/1",
                "property": spec["property"],
                "tenants": [tenant],
                "key_infos": [{"label": k, "value": v} for k, v in spec["key_infos"]],
            }
            if spec is PROPERTIES[0]:
                bundle["contacts"] = CONTACTS
                bundle["inventory"] = INVENTORY
                bundle["events"] = [{"kind": "works", "date": f"{YEAR}-05-20", "title": "Chauffe-eau remplacé"},
                                    {"kind": "assembly", "date": f"{YEAR}-06-12", "title": "Assemblée générale"}]
            import_bundle(client, bundle)

        conn = db()
        props = {name: pid for pid, name in conn.execute("select id, name from properties")}
        tenants = {name: (tid, pid) for tid, name, pid in conn.execute("select id, name, property_id from tenants")}
        studio = props["Studio Capitole"]

        # Photos: an illustrated facade (cover) and a few rooms.
        for spec in PROPERTIES:
            pid = props[spec["property"]["name"]]
            files = [("files", ("facade.jpg", jpeg(facade(*spec["cover"])), "image/jpeg"))]
            check(client.post(f"/properties/{pid}/photos/upload", data={"room": "outdoor"}, files=files), "photos")
            if pid == studio:
                # Named like phone photos renamed by hand, so the inventory suggests them.
                files = [("files", (name, jpeg(room(*colors)), "image/jpeg")) for name, colors in [
                    ("canape-bleu-sejour.jpg", ("#efe6dc", "#b98f6a", "#2b4c8c")),
                    ("sejour-vue-fenetre.jpg", ("#e3ebf3", "#9c7b5c", "#a64f39")),
                    ("table-et-chaises.jpg", ("#f2ece4", "#c9a47e", "#466e5a"))]]
                check(client.post(f"/properties/{pid}/photos/upload", data={"room": "living_room"}, files=files),
                      "photos")

        # Documents: upload real PDFs, then file them with the import (folder, category, date, amount).
        files = [("files", (name, text_pdf(title, lines), "application/pdf"))
                 for name, _f, _c, _d, _s, _a, title, lines in DOCUMENTS]
        check(client.post(f"/properties/{studio}/documents/upload", files=files), "documents")
        import_bundle(client, {"schema": "gestion-locative/1", "documents": [
            {"match": {"file_name": name}, "folder": folder, "category": category, "doc_date": day,
             "supplier": supplier, "amount_eur": amount}
            for name, folder, category, day, supplier, amount, _t, _l in DOCUMENTS]}, studio, policy="overwrite")

        # Rent due on the 5th, so late payments show on the dashboard.
        for spec in PROPERTIES:
            t = spec["tenant"]
            tid, pid = tenants[t["name"]]
            check(client.post(f"/properties/{pid}/tenants/{tid}/edit", data={
                "name": t["name"], "phone": t["phone"], "email": t["email"], "rent": str(t["rent_eur"]),
                "charges": str(t["charges_eur"]), "deposit": str(t["deposit_eur"]),
                "lease_start": t["lease_start"], "rent_due_day": "5",
                "rent_tracking_since": t["lease_start"][:7],
            }, follow_redirects=False), "tenant due day")

        # Rents: every month paid since the lease started, except last month for Hugo Petit (overdue).
        for name, (tid, pid) in tenants.items():
            start = date.fromisoformat(next(s["tenant"]["lease_start"] for s in PROPERTIES if s["tenant"]["name"] == name))
            month = date(start.year, start.month, 1)
            while month <= date(YEAR, TODAY.month, 1):
                last = date(YEAR, TODAY.month, 1).replace(day=1).toordinal() - 1
                if not (name == "Hugo Petit" and month == date.fromordinal(last).replace(day=1)):
                    check(client.post(f"/properties/{pid}/tenants/{tid}/rent/{month:%Y-%m}", data={"is_paid": "1"},
                                      follow_redirects=False), "rent")
                month = date(month.year + month.month // 12, month.month % 12 + 1, 1)

        for index, day, category, label, amount, company in EXPENSES:
            pid = props[PROPERTIES[index]["property"]["name"]]
            check(client.post(f"/properties/{pid}/expenses", data={
                "label": label, "amount": amount, "spent_on": day, "category": category, "company": company,
            }, follow_redirects=False), "expense")

        for name, title, days in [("Studio Capitole", "Faire ramoner la cheminée", 6),
                                  ("T3 Saint-Cyprien", "Relancer le syndic pour la toiture", 12),
                                  ("Maison Balma", "Entretien de la chaudière", 16)]:
            due = date.fromordinal(TODAY.toordinal() + days)
            check(client.post(f"/properties/{props[name]}/tasks", data={"title": title, "due_date": due.isoformat()},
                              follow_redirects=False), "task")

        contacts = {name: cid for cid, name in conn.execute("select id, display_name from contacts")}
        for contact, kind, direction, minutes, subject, summary, when in [
            ("Plomberie Martin", "call", "outgoing", "6", "Fuite sous l’évier",
             "Intervention prévue jeudi matin, devis envoyé par mail.", f"{YEAR}-05-12T09:30"),
            ("Plomberie Martin", "email", "incoming", "", "Facture chauffe-eau",
             "Facture n° 2026-118 jointe, 850 € TTC.", f"{YEAR}-05-20T17:05"),
            ("Syndic Capitole", "letter", "incoming", "", "Convocation AG", "AG le 12 juin, ravalement à l’ordre du jour.",
             f"{YEAR}-05-25T10:00"),
            ("Léa Martin", "sms", "incoming", "", "Clé de la boîte aux lettres", "Clé perdue, un double est chez la voisine.",
             f"{YEAR}-10-03T18:40"),
            ("Agence Garonne Immo", "visit", "none", "45", "Estimation du loyer", "Loyer de marché estimé entre 540 et 560 €.",
             f"{YEAR}-11-18T14:00"),
        ]:
            check(client.post(f"/contacts/{contacts[contact]}/interactions", data={
                "kind": kind, "direction": direction, "duration_minutes": minutes, "subject": subject,
                "summary": summary, "occurred_at": when, "property_id": str(studio),
            }), "interaction")

        lea, _ = tenants["Léa Martin"]
        check(client.post(f"/properties/{studio}/inspections/entry", data={
            "tenant_id": str(lea), "inspection_date": f"{YEAR - 1}-12-01"}, follow_redirects=False), "inspection")
        check(client.post(f"/properties/{studio}/listings/new", follow_redirects=False), "listing")
        add_landlord_features(client, conn, props, tenants)
    from app.config import settings
    from app.db import engine
    from app.services.text_index import index_pending

    index_pending(engine, settings)  # search works at once, and after every reset
    print(f"Demo data ready in {DATA_DIR}")


def days_ago(days: int) -> str:
    return date.fromordinal(TODAY.toordinal() - days).isoformat()


def add_landlord_features(client: Client, conn: sqlite3.Connection, props: dict, tenants: dict) -> None:
    """Profile, SCI, diagnostics, maintenance, claim, guarantee and an accepted loan (version 2)."""
    studio, t3, house = props["Studio Capitole"], props["T3 Saint-Cyprien"], props["Maison Balma"]
    check(client.post("/settings/account/profile", data={
        "first_name": "Claire", "last_name": "Fabre", "phone": "06 45 78 12 90", "email": "claire.fabre@example.org",
        "postal_address": "3 allée Jean Jaurès\n31000 Toulouse"}, follow_redirects=False), "profile")

    check(client.post("/entities", data={"name": "SCI Les Vignes", "kind": "sci_ir", "siren": "812 345 678",
                                         "address": "18 chemin des Vignes\n31130 Balma"}, follow_redirects=False), "SCI")
    entity = conn.execute("select id from entities").fetchone()[0]
    check(client.post(f"/properties/{house}/edit", data={
        "kind": "other", "name": "Maison Balma", "address": "18 chemin des Vignes, 31130 Balma", "surface_m2": "96",
        "purchase_price": "245000", "purchase_date": f"{YEAR - 3}-01-20", "entity_id": str(entity)},
        follow_redirects=False), "assign SCI")

    for pid, kind, done, dpe in [(studio, "dpe", "2024-09-10", "C"), (studio, "electricity", "2023-11-04", ""),
                                 (studio, "erp", days_ago(200), ""), (studio, "lead", "2019-06-12", ""),
                                 (t3, "dpe", "2023-03-15", "F"), (t3, "gas", days_ago(2300), "")]:
        check(client.post(f"/properties/{pid}/diagnostics", data={"kind": kind, "done_on": done, "dpe_class": dpe},
                          follow_redirects=False), "diagnostic")

    for pid, label, company, every, due, cost in [
        (house, "Entretien de la chaudière", "Chauffage Occitan", "12", days_ago(-24), "120"),
        (house, "Ramonage", "Ramonage du Lauragais", "12", days_ago(-75), "70"),
        (studio, "Contrôle de la VMC", "Air Sain 31", "24", days_ago(-140), "90")]:
        check(client.post(f"/properties/{pid}/maintenance", data={
            "label": label, "company": company, "every_months": every, "next_due": due, "cost": cost},
            follow_redirects=False), "maintenance")

    check(client.post(f"/properties/{studio}/claims", data={
        "kind": "water", "title": "Fuite du ballon d’eau chaude", "occurred_on": days_ago(9), "declared_on": days_ago(7),
        "insurer": "MAIF", "reference": "SIN-24-08812", "claimed": "1450",
        "notes": "Plafond de la salle de bains taché chez le voisin du dessous. Constat amiable signé."},
        follow_redirects=False), "claim")
    check(client.post(f"/properties/{t3}/claims", data={
        "kind": "glass", "title": "Vitre de la porte-fenêtre fêlée", "occurred_on": days_ago(2)},
        follow_redirects=False), "claim open")

    hugo, _ = tenants["Hugo Petit"]
    check(client.post(f"/properties/{t3}/tenants/{hugo}/guarantees", data={
        "kind": "visale", "reference": "V-2026-551203", "limit": "18720"}, follow_redirects=False), "guarantee")

    check(client.post(f"/properties/{house}/applications/new", data={"bank_name": "Banque Populaire Occitane"},
                      follow_redirects=False), "loan")
    loan = conn.execute("select id from loan_applications where property_id = ?", (house,)).fetchone()[0]
    check(client.post(f"/properties/{house}/applications/{loan}/edit", data={
        "status": "accepted", "amount": "150000", "rate": "3.45", "duration_months": "240", "insurance_rate": "0.19",
        "insurance_basis": "remaining", "fees": "800", "applied_on": f"{YEAR - 3}-01-04", "decided_on": f"{YEAR - 3}-02-10",
        "disbursed_on": f"{YEAR - 3}-02-17", "first_payment_on": f"{YEAR - 3}-03-05"},
        follow_redirects=False), "loan terms")
    check(client.post(f"/properties/{house}/applications/{loan}/interest/{YEAR}", follow_redirects=False), "interest")
    add_recent_features(client, conn, props, tenants)


def signature_image() -> bytes:
    """A handwritten-looking scribble, the landlord's scanned signature."""
    import math

    im = Image.new("RGB", (900, 300), "white")
    d = ImageDraw.Draw(im)
    points = [(60 + x * 7, 170 + 55 * math.sin(x / 6) * math.exp(-x / 160) - x / 3) for x in range(110)]
    d.line(points, fill="#1d2a55", width=7, joint="curve")
    d.line([(420, 210), (840, 160)], fill="#1d2a55", width=5)
    return jpeg(im)


def add_recent_features(client: Client, conn: sqlite3.Connection, props: dict, tenants: dict) -> None:
    """Version 2.0 additions: signature, parking with its badges, contracts and their bills,
    candidates with combined situations, and the rent revision letter."""
    studio, t3 = props["Studio Capitole"], props["T3 Saint-Cyprien"]
    check(client.post("/settings/account/signature", files={"signature": ("signature.jpg", signature_image(), "image/jpeg")},
                      follow_redirects=False), "signature")

    # A parking space let on its own: no inventory, but a badge and a remote to get back.
    import_bundle(client, {"schema": "gestion-locative/1",
                           "property": {"name": "Parking Jean Jaurès", "kind": "parking", "floor": "-2", "lot": "Place 76",
                                        "address": "17 allées Jean Jaurès, 31000 Toulouse"},
                           "tenants": [{"name": "Marc Durand", "phone": "06 70 11 22 33", "email": "marc.durand@example.org",
                                        "rent_eur": 75, "charges_eur": 5, "deposit_eur": 75, "lease_start": f"{YEAR - 1}-03-01"}]})
    parking = conn.execute("select id from properties where name = 'Parking Jean Jaurès'").fetchone()[0]
    marc = conn.execute("select id from tenants where property_id = ?", (parking,)).fetchone()[0]
    for kind, label, notes in [("badge", "n° 4512", "Caution de 30 €"), ("remote", "Portail du sous-sol", None)]:
        check(client.post(f"/properties/{parking}/access-items", data={
            "kind": kind, "label": label, "quantity": "1", "tenant_id": str(marc), "handed_on": f"{YEAR - 1}-03-01",
            "notes": notes or ""}, follow_redirects=False), "access item")
    check(client.post(f"/properties/{parking}/access-items", data={"kind": "key", "label": "Double du badge", "quantity": "1"},
                      follow_redirects=False), "spare key")

    # Insurance contracts of the studio, the premium notice filed as a bill and linked to its payment.
    bills = [("Échéance PNO MAIF.pdf", "Avis d'échéance", ["Assurance propriétaire non occupant", "Prime annuelle : 145 euros"],
              f"{YEAR}-02-20", "MAIF", 145),
             ("Facture EDF novembre.pdf", "Facture d'électricité", ["Logement vacant entre deux locataires", "Montant : 38 euros"],
              f"{YEAR}-11-28", "EDF", 38)]
    check(client.post(f"/properties/{t3}/documents/upload", files=[
        ("files", (name, text_pdf(title, lines), "application/pdf")) for name, title, lines, *_ in bills]), "bills")
    import_bundle(client, {"schema": "gestion-locative/1", "documents": [
        {"match": {"file_name": name}, "folder": "Factures courantes", "category": "Factures courantes", "doc_date": day,
         "supplier": supplier, "amount_eur": amount} for name, _t, _l, day, supplier, amount in bills]}, t3, policy="overwrite")
    check(client.post(f"/properties/{t3}/documents/upload", files=[("files", (
        "Attestation PNO.pdf", text_pdf("Attestation d'assurance", ["Propriétaire non occupant", "Valable toute l'année"]),
        "application/pdf"))]), "certificate")
    import_bundle(client, {"schema": "gestion-locative/1", "documents": [
        {"match": {"file_name": "Attestation PNO.pdf"}, "folder": "Assurance", "category": "Attestations",
         "doc_date": f"{YEAR}-01-05", "supplier": "MAIF"}]}, t3, policy="overwrite")
    for data in [
        {"kind": "pno", "provider": "MAIF", "contract_number": "PNO-0451-22", "cost": "145", "cost_period": "year",
         "paid_by": "landlord", "start_on": f"{YEAR - 2}-03-01", "phone": "09 72 72 15 15",
         "key_info": "Dégât des eaux, incendie, responsabilité civile\nFranchise : 150 €"},
        {"kind": "gli", "provider": "Garantme", "contract_number": "GLI-88120", "cost": "23", "cost_period": "month",
         "paid_by": "landlord", "start_on": f"{YEAR}-02-01", "key_info": "Plafond 90 000 €, sans carence"},
        {"kind": "electricity", "provider": "EDF", "cost": "38", "cost_period": "month", "paid_by": "landlord",
         "vacancy_only": "on", "key_info": "PDL 21 45 789 012 34, 6 kVA"},
    ]:
        check(client.post(f"/properties/{t3}/contracts", data=data, follow_redirects=False), "contract")
    pno = conn.execute("select id from property_contracts where property_id = ? and kind = 'pno'", (t3,)).fetchone()[0]
    bill = conn.execute("select id from documents where display_name like 'Échéance PNO%'").fetchone()[0]
    check(client.post(f"/properties/{t3}/contracts/{pno}/payment", data={
        "amount": "145", "paid_on": f"{YEAR}-03-01", "invoice_id": str(bill)}, follow_redirects=False), "contract payment")

    # Candidates for the studio: combined situations, a guarantor, documents received.
    for data in [
        {"name": "Inès Garcia", "email": "ines.garcia@example.org", "phone": "06 33 44 55 66", "status": "visited",
         "occupation": ["cdd", "apprentice", "student"], "income": "1150", "guarantee": "person",
         "visit_at": f"{days_ago(3)}T18:00"},
        {"name": "Thomas Leroy", "email": "thomas.leroy@example.org", "status": "file", "occupation": ["cdi"],
         "income": "2400", "guarantee": ""},
        {"name": "Sarah Benali", "email": "sarah.benali@example.org", "status": "visit", "occupation": ["temp"],
         "income": "1300", "guarantee": "", "visit_at": f"{days_ago(-2)}T12:30"},
    ]:
        check(client.post(f"/properties/{studio}/candidates", data=data, follow_redirects=False), "candidate")
    ines = conn.execute("select id from candidates where name = 'Inès Garcia'").fetchone()[0]
    check(client.post(f"/properties/{studio}/candidates/{ines}/guarantors", data={
        "name": "Nadia Garcia", "relation": "mère", "income": "2900"}, follow_redirects=False), "guarantor")
    check(client.post(f"/properties/{studio}/candidates/{ines}/documents", data={"doc": [
        "t:Pièce d’identité en cours de validité (recto verso)",
        "t:Locataire : 3 dernières quittances de loyer ou attestation du précédent bailleur",
        "t:Étudiant : certificat de scolarité ou carte d’étudiant de l’année en cours"]}, follow_redirects=False), "checks")

    # The yearly revision of the studio's rent, with the quarter of the index for the letter.
    lea, _ = tenants["Léa Martin"]
    check(client.post(f"/properties/{studio}/tenants/{lea}/revision", data={
        "irl_old": "145,77", "irl_new": "148,06", "irl_quarter": "3", "irl_year": str(YEAR),
        "effective_date": f"{YEAR}-12-01"}, follow_redirects=False), "revision")
    add_demo_extras(client, conn, props, tenants)


def add_demo_extras(client: Client, conn: sqlite3.Connection, props: dict, tenants: dict) -> None:
    """What the demo adds to the promo data: a furnished flat let by the night, a flat-share,
    a co-owner, letters, a finished entry inspection, an online listing, done tasks and the
    tenant's own space (its secret link is kept in ``demo.json`` for the guided tour)."""
    studio, t3, house = props["Studio Capitole"], props["T3 Saint-Cyprien"], props["Maison Balma"]
    claire = conn.execute("select id from users where name = 'Claire'").fetchone()[0]

    # A co-owner who helps with two properties (the user list and sharing).
    check(client.post("/users", data={"name": "Julien"}, follow_redirects=False), "second user")
    julien = conn.execute("select id from users where name = 'Julien'").fetchone()[0]
    client.cookies.set("current_user_id", str(claire))
    for pid, role in [(t3, "manager"), (house, "viewer")]:
        check(client.post(f"/properties/{pid}/sharing", data={"user_id": str(julien), "role": role},
                          follow_redirects=False), "sharing")

    # A furnished flat let by the night: bookings over the last months and the next weeks.
    import_bundle(client, {"schema": "gestion-locative/1", "property": {
        "name": "T2 Carmes", "kind": "apartment", "address": "7 rue des Polinaires, 31000 Toulouse",
        "surface_m2": 38, "floor": "1", "purchase_price_eur": 162000, "purchase_date": f"{YEAR - 2}-04-12"},
        "key_infos": [{"label": "Boîte à clés", "value": "Code 1984, à droite de la porte"},
                      {"label": "Wi-Fi", "value": "Carmes-38 / mot de passe sur le frigo"}]})
    carmes = conn.execute("select id from properties where name = 'T2 Carmes'").fetchone()[0]
    props["T2 Carmes"] = carmes
    check(client.post(f"/properties/{carmes}/photos/upload", data={"room": "outdoor"},
                      files=[("files", ("facade.jpg", jpeg(facade("#c98166", "#5b6f8f")), "image/jpeg"))]), "photos")
    for guest, platform, start, nights, people, amount, fees, tax in [
        ("Emma Lefèvre", "Airbnb", 95, 3, 2, 285, 43, 7.2), ("Lucas Moreau", "Booking.com", 80, 5, 1, 410, 62, 6),
        ("Famille Ngoma", "Direct", 61, 7, 4, 640, 0, 33.6), ("Chloé Bernard", "Airbnb", 40, 2, 2, 198, 30, 4.8),
        ("Antoine Rey", "Abritel", 22, 4, 3, 372, 45, 14.4), ("Julia Weber", "Airbnb", 9, 3, 2, 300, 45, 7.2),
        ("Nathan Simon", "Booking.com", -6, 2, 2, 210, 32, 4.8), ("Léna Dubois", "Direct", -18, 6, 2, 520, 0, 14.4)]:
        check(client.post(f"/properties/{carmes}/bookings", data={
            "guest": guest, "platform": platform, "check_in": days_ago(start), "check_out": days_ago(start - nights),
            "guests": str(people), "amount": str(amount), "fees": str(fees), "tourist_tax": str(tax).replace(".", ",")},
            follow_redirects=False), "booking")
    for day, category, label, amount, company in [(days_ago(70), "works", "Linge de maison et vaisselle", "320", "Ikea"),
                                                  (days_ago(30), "other", "Ménage entre deux séjours (forfait)", "180", "Net’Carmes")]:
        check(client.post(f"/properties/{carmes}/expenses", data={
            "label": label, "amount": amount, "spent_on": day, "category": category, "company": company},
            follow_redirects=False), "expense")

    # A flat-share: Hugo shares the T3 with a co-tenant, half of the rent each.
    hugo, _ = tenants["Hugo Petit"]
    check(client.post(f"/properties/{t3}/tenants/{hugo}/cotenants", data={
        "name": "Camille Roux", "email": "camille.roux@example.org", "phone": "06 21 43 65 87", "share": "50",
        "joined_on": f"{YEAR}-02-01"}, follow_redirects=False), "cotenant")
    contacts = {name: cid for cid, name in conn.execute("select id, display_name from contacts")}
    if "Hugo Petit" in contacts:
        check(client.post(f"/contacts/{contacts['Hugo Petit']}/interactions", data={
            "kind": "call", "direction": "outgoing", "duration_minutes": "4", "subject": "Loyer du mois dernier",
            "summary": "Virement oublié, il le fait avant la fin de la semaine.", "occurred_at": f"{days_ago(6)}T12:15",
            "property_id": str(t3)}), "interaction")

    # Letters: a visit proposal waiting in drafts, a refusal already sent.
    for name, kind, sent in [("Sarah Benali", "visit", False), ("Thomas Leroy", "refuse", True)]:
        candidate = conn.execute("select id from candidates where name = ?", (name,)).fetchone()[0]
        response = check(client.post("/letters", data={"kind": kind, "recipient": f"c{candidate}"}, follow_redirects=False),
                         "letter")
        letter = int(response.headers["location"].rsplit("/", 1)[1])
        if sent:
            check(client.post(f"/letters/{letter}/sent", follow_redirects=False), "letter sent")

    # The studio's entry inspection, done and locked: meters, people present, keys.
    inspection = conn.execute("select id from inspections where property_id = ?", (studio,)).fetchone()[0]
    for kind, label, reading, unit in [("electricity", "Compteur Linky (HP/HC)", "12 408", "kWh"),
                                       ("water_cold", "Eau froide", "348,2", "m³")]:
        check(client.post(f"/properties/{studio}/inspections/{inspection}/meters", data={
            "kind": kind, "label": label, "reading": reading, "unit": unit}, follow_redirects=False), "meter")
    check(client.post(f"/properties/{studio}/inspections/{inspection}/header", data={
        "present_people": "Claire Fabre (bailleresse), Léa Martin (locataire)",
        "keys_notes": "2 clés de la porte, 1 badge de l’immeuble, 1 clé de boîte aux lettres",
        "general_notes": "Logement propre, peintures refaites en novembre."}, follow_redirects=False), "inspection header")
    check(client.post(f"/properties/{studio}/inspections/{inspection}/finalize", data={"ignore_unchecked": "on"},
                      follow_redirects=False), "finalize")

    # The listing of the studio is online since last week.
    listing = conn.execute("select id from listings where property_id = ?", (studio,)).fetchone()[0]
    check(client.post(f"/properties/{studio}/listings/{listing}/online", data={
        "published_on": days_ago(5), "external_url": "https://annonces.example.org/studio-capitole"},
        follow_redirects=False), "listing online")

    # Done tasks, so the agenda shows history too.
    for pid, title, day in [(studio, "Changer le joint de la douche", days_ago(20)),
                            (t3, "Envoyer l’avis d’échéance de janvier", days_ago(40))]:
        check(client.post(f"/properties/{pid}/tasks", data={"title": title, "due_date": day}, follow_redirects=False), "task")
        task = conn.execute("select id from tasks where title = ?", (title,)).fetchone()[0]
        check(client.post(f"/properties/{pid}/tasks/{task}/done", follow_redirects=False), "task done")

    # Léa's tenant space: she reported a broken handle from it (it became a task).
    lea, _ = tenants["Léa Martin"]
    page = check(client.post(f"/properties/{studio}/tenants/{lea}/portal", follow_redirects=False), "portal link").text
    token = re.search(r"/locataire/([A-Za-z0-9_-]{20,})", page).group(1)
    check(client.post(f"/locataire/{token}/signalement", data={
        "text": "La poignée de la fenêtre de la chambre ne tient plus, elle tourne dans le vide."},
        follow_redirects=False), "portal report")
    (DATA_DIR / "demo.json").write_text(json.dumps({"portal_token": token}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()

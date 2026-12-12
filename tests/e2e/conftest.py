"""Browser tests: the real app (uvicorn) on the promo demo data, driven by Playwright.

Off by default (the Pi has no browser). Run them with the dev requirements:

    python -m playwright install chromium
    E2E=1 python -m pytest tests/e2e

E2E_CHROMIUM may name a Chromium binary to use instead of Playwright's own.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

if os.environ.get("E2E") != "1":
    pytest.skip("browser tests: set E2E=1", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def base_url(tmp_path_factory):
    data = tmp_path_factory.mktemp("e2e") / "data"
    env = {**os.environ, "APP_DATA_DIR": str(data), "LIBRARY_SCAN_ON_STARTUP": "0", "MAIL_SYNC_INTERVAL_MIN": "0",
           "CALDAV_SYNC_INTERVAL_MIN": "0", "BACKUP_HOUR": "-1", "DEMO_ENABLED": "0", "APP_BACKUP_DIR": str(data.parent / "backups")}
    env.pop("APP_LIBRARY_DIR", None)
    subprocess.run([sys.executable, "promo/scripts/seed_demo.py"], cwd=ROOT, env=env, check=True,
                   stdout=subprocess.DEVNULL)
    port = _free_port()
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                              cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(60):
        try:
            urllib.request.urlopen(f"{url}/health", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    else:
        server.terminate()
        pytest.fail("the app did not start")
    yield url
    server.terminate()
    server.wait(timeout=10)


@pytest.fixture(scope="session")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.environ.get("E2E_CHROMIUM") or None)
        yield browser
        browser.close()


def _context(browser, base_url, **options):
    context = browser.new_context(base_url=base_url, **options)
    context.add_cookies([{"name": "current_user_id", "value": "1", "url": base_url}])
    return context


@pytest.fixture
def page(browser, base_url):
    context = _context(browser, base_url, viewport={"width": 1280, "height": 900})
    page = context.new_page()
    page.on("dialog", lambda dialog: dialog.accept())
    yield page
    context.close()


@pytest.fixture
def phone(browser, base_url):
    context = _context(browser, base_url, viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    yield context.new_page()
    context.close()

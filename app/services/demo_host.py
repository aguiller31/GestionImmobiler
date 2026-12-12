"""The demo offered on the sign-in page (``DEMO_ENABLED``, on by default).

The demo runs as a separate server process (``DEMO_MODE=1``), with its own data in
``settings.demo_path`` and only the environment ``demo.demo_env`` gives it: it never sees the real
database, files or secrets. The main application forwards to it the requests of a browser that
chose « Découvrir la démo » (see app/demo_proxy.py), so it needs no other port or address.

To stay light on a Raspberry Pi: the data is built in the background a minute after start-up
(again each month), the process starts at the first visit and stops after ``DEMO_IDLE_MIN``
minutes without a request; it starts again from the original data.
"""

from __future__ import annotations

import http.client
import logging
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from app.config import settings
from app.services import demo

logger = logging.getLogger(__name__)

START_TIMEOUT_SEC = 120
_lock = threading.Lock()
_state: dict = {"process": None, "port": None, "started": 0.0, "last": 0.0, "seeding": None, "error": None}
_stop = threading.Event()
_watcher: threading.Thread | None = None


def enabled(config=None) -> bool:
    config = config or settings
    return bool(getattr(config, "demo_enabled", False)) and not getattr(config, "demo_mode", False)


def root(config=None) -> Path:
    return (config or settings).demo_path


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _healthy(port: int) -> bool:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        conn.request("GET", "/health")
        ok = conn.getresponse().status == 200
        conn.close()
        return ok
    except OSError:
        return False


def _seed_worker(path: Path, nice: bool) -> None:
    try:
        demo.seed(path, nice=nice)
        _state["error"] = None
    except subprocess.CalledProcessError as exc:
        logger.error("demo data could not be built: %s", (exc.stderr or b"")[-2000:].decode("utf-8", "replace"))
        _state["error"] = "Les données de la démo n’ont pas pu être créées (voir le journal du serveur)."
    except Exception as exc:  # noqa: BLE001 — the real application must keep running
        logger.exception("demo data could not be built")
        _state["error"] = f"Les données de la démo n’ont pas pu être créées ({type(exc).__name__})."


def prepare(config=None, nice: bool = True) -> bool:
    """Build the demo data in the background when it is missing or from an earlier month.
    Returns True while it is being built."""
    path = root(config)
    with _lock:
        thread = _state["seeding"]
        if thread is not None and thread.is_alive():
            return True
        if not demo.needs_seed(path):
            return False
        if _state["process"] is not None:
            _stop_process()  # its data is about to be replaced
        thread = threading.Thread(target=_seed_worker, args=(path, nice), name="demo-seed", daemon=True)
        _state["seeding"] = thread
        thread.start()
        return True


def _fresh_data(path: Path) -> None:
    """Each start begins from the original data: what the previous visitors changed is gone."""
    pristine, data = path / "data.pristine", path / "data"
    if not (pristine / "app.db").is_file():
        return
    shutil.rmtree(data, ignore_errors=True)
    shutil.copytree(pristine, data, ignore=shutil.ignore_patterns(demo.SEEDED_MARK))


def _stop_process() -> None:
    process = _state["process"]
    _state["process"] = _state["port"] = None
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()


def ensure_started(config=None) -> str:
    """« ready », « seeding », « starting » or « error »: what a visitor who asked for the demo
    is waiting for. Starts whatever is missing."""
    config = config or settings
    if prepare(config, nice=False):
        return "seeding"
    if _state["error"] and demo.needs_seed(root(config)):
        return "error"
    with _lock:
        process = _state["process"]
        if process is None or process.poll() is not None:
            port = _free_port()
            _fresh_data(root(config))
            data = root(config) / "data"
            log = (root(config) / "server.log").open("ab")
            command = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                       "--port", str(port), "--workers", "1", "--log-level", "warning"]
            _state["process"] = subprocess.Popen(command, cwd=demo.ROOT, env=demo.demo_env(data),
                                                 stdout=log, stderr=subprocess.STDOUT)
            log.close()
            _state.update(port=port, started=time.monotonic(), last=time.monotonic(), error=None)
            return "starting"
        port, started = _state["port"], _state["started"]
    if _healthy(port):
        return "ready"
    if time.monotonic() - started > START_TIMEOUT_SEC:
        with _lock:
            _stop_process()
        _state["error"] = "La démo n’a pas démarré à temps (voir demo/server.log)."
        return "error"
    return "starting"


def error_message() -> str:
    return _state["error"] or "La démo n’a pas pu démarrer."


def running_port() -> int | None:
    """The port of the demo server, if it runs; marks the demo as used now."""
    process = _state["process"]
    if process is None or process.poll() is not None:
        return None
    _state["last"] = time.monotonic()
    return _state["port"]


def _watch(config) -> None:
    if _stop.wait(60):
        return
    if enabled(config):
        prepare(config)  # after start-up, so the visitor of the sign-in page does not wait
    while not _stop.wait(60):
        idle = getattr(config, "demo_idle_min", 20)
        with _lock:
            if idle and _state["process"] is not None and time.monotonic() - _state["last"] > idle * 60:
                logger.info("demo stopped after %s minutes without a visit", idle)
                _stop_process()
        if enabled(config) and _state["process"] is None:
            prepare(config)  # a new month: fresh dates for the next visitor


def start(config=None) -> None:
    global _watcher
    config = config or settings
    if not enabled(config):
        return
    _stop.clear()
    _watcher = threading.Thread(target=_watch, args=(config,), name="demo-host", daemon=True)
    _watcher.start()


def stop() -> None:
    _stop.set()
    with _lock:
        _stop_process()

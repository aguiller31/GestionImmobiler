"""Update the application from its git repository, from the interface (administrator only).

The service runs from a git checkout (``/opt/gestion-locative``). The administrator picks a branch
of the remote, fetches it, sees the new commits, then chooses to switch to that branch and/or to
bring it up to date. Only fast-forwards are made: a local change or a diverged branch is refused,
never overwritten. The previous branch and commit are kept to go back. After an update the service
stops with exit code 75, and systemd (``Restart=on-failure``) starts it again on the new code.

Every git command is an argument list (no shell) with a timeout and without interactive prompts;
a branch name is used only when it is one of the remote's branches.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REMOTE = "origin"
RESTART_EXIT_CODE = 75
STATE_FILE = "update-state.json"
logger = logging.getLogger(__name__)
MAX_COMMITS = 50
# Files whose change needs more than a restart.
WATCHED = {
    "requirements.txt": "Nouvelles dépendances Python : elles seront installées.",
    "app/db.py": "Modifie la base (migrations) : faites une sauvegarde avant.",
    "deploy/gestion-locative.service": "Le service systemd a changé : recopiez-le à la main (voir docs/operations.md).",
    ".env.example": "Nouveaux réglages possibles dans .env (voir .env.example).",
}

_restart_requested = False


class UpdateError(Exception):
    """A git step failed or was refused; the message is shown to the administrator."""


# ------------------------------------------------------------------ git


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_SSH_COMMAND="ssh -o BatchMode=yes", LC_ALL="C")
    return env


def git(root: Path, *args: str, timeout: int = 30) -> str:
    try:
        done = subprocess.run(["git", *args], cwd=root, env=_env(), capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(f"git {args[0]} : délai dépassé ({timeout} s).") from exc
    except OSError as exc:
        raise UpdateError("git est introuvable sur le serveur.") from exc
    if done.returncode != 0:
        message = (done.stderr or done.stdout).strip().splitlines()
        raise UpdateError(f"git {args[0]} a échoué : {message[-1] if message else done.returncode}")
    return done.stdout.strip()


def is_repository(root: Path | None = None) -> bool:
    root = root or ROOT
    return (root / ".git").exists() and shutil.which("git") is not None


def under_systemd() -> bool:
    """systemd sets INVOCATION_ID for the services it starts: it will restart the service."""
    return bool(os.environ.get("INVOCATION_ID"))


def available(config, session, user, signed_in: bool, root: Path | None = None) -> str | None:
    """Why the update page is closed to this user, or None when it is open."""
    root = root or ROOT
    from app.services.users import admin_user

    if getattr(config, "demo_mode", False):
        from app.services.demo import NO_UPDATE

        return NO_UPDATE
    if not config.self_update:
        return "La mise à jour depuis l’interface est désactivée : ajoutez APP_SELF_UPDATE=1 dans .env."
    if not config.admin_username:
        return "Réservé à l’administrateur : définissez ADMIN_USERNAME dans .env."
    admin = admin_user(session, config.admin_username)
    if admin is None or user is None or user.id != admin.id:
        return "Réservé à l’administrateur."
    if not signed_in:
        return "Connectez-vous avec votre mot de passe pour mettre à jour l’application."
    if not is_repository(root):
        return "L’application ne tourne pas depuis un dépôt git (image Docker ?) : mettez-la à jour comme vous l’avez installée."
    return None


def _clean_url(url: str) -> str:
    """The remote's address without a password or token."""
    if "://" in url and "@" in url.split("://", 1)[1].split("/", 1)[0]:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://{rest.split('@', 1)[1]}"
    return url


@dataclass
class Status:
    branch: str
    commit: str
    subject: str
    date: str
    dirty: list[str]
    remote: str
    branches: list[str]
    fetched_at: datetime | None


def status(root: Path | None = None) -> Status:
    root = root or ROOT
    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    commit, date, subject = git(root, "log", "-1", "--format=%h%x1f%cs%x1f%s").split("\x1f")
    dirty = git(root, "diff", "--name-only", "HEAD").splitlines()  # tracked files changed here
    try:
        remote = _clean_url(git(root, "remote", "get-url", REMOTE))
    except UpdateError:
        remote = ""
    fetch_head = root / ".git" / "FETCH_HEAD"
    return Status(
        branch=branch, commit=commit, subject=subject, date=date, dirty=dirty, remote=remote,
        branches=remote_branches(root),
        fetched_at=datetime.fromtimestamp(fetch_head.stat().st_mtime) if fetch_head.exists() else None,
    )


def remote_branches(root: Path | None = None) -> list[str]:
    root = root or ROOT
    prefix = f"refs/remotes/{REMOTE}/"
    names = git(root, "for-each-ref", "--format=%(refname)", prefix).splitlines()
    return sorted(name[len(prefix):] for name in names if name.startswith(prefix) and name != prefix + "HEAD")


def fetch(root: Path | None = None) -> None:
    root = root or ROOT
    git(root, "fetch", "--prune", REMOTE, timeout=120)


def _checked(root: Path, branch: str) -> str:
    if branch not in remote_branches(root):
        raise UpdateError(f"La branche « {branch} » n’existe pas sur le dépôt distant : récupérez les nouveautés.")
    return branch


@dataclass
class Commit:
    sha: str
    date: str
    author: str
    subject: str


@dataclass
class Comparison:
    branch: str
    target: str
    is_current: bool
    ahead: int  # commits of the remote branch missing here
    behind: int  # local commits missing on the remote branch
    commits: list[Commit]
    files: list[str]
    warnings: list[str] = field(default_factory=list)

    @property
    def fast_forward(self) -> bool:
        return self.behind == 0


def compare(branch: str, root: Path | None = None) -> Comparison:
    root = root or ROOT
    branch = _checked(root, branch)
    target = f"{REMOTE}/{branch}"
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    ahead = int(git(root, "rev-list", "--count", f"HEAD..{target}"))
    # Commits that would block a fast-forward: those of the local branch missing on the remote.
    local = "HEAD" if branch == current else f"refs/heads/{branch}"
    has_local = branch == current or bool(git(root, "for-each-ref", "--format=%(refname)", local))
    behind = int(git(root, "rev-list", "--count", f"{target}..{local}")) if has_local else 0
    log = git(root, "log", f"--max-count={MAX_COMMITS}", "--format=%h%x1f%cs%x1f%an%x1f%s", f"HEAD..{target}")
    commits = [Commit(*line.split("\x1f", 3)) for line in log.splitlines() if line]
    files = git(root, "diff", "--name-only", "HEAD", target).splitlines()  # what the update would change
    return Comparison(
        branch=branch, target=git(root, "rev-parse", "--short", target), is_current=branch == current,
        ahead=ahead, behind=behind, commits=commits, files=files,
        warnings=[text for path, text in WATCHED.items() if path in files],
    )


# ------------------------------------------------------------------ apply


def _state_path(config) -> Path:
    return Path(config.data_dir) / STATE_FILE


def previous(config) -> dict | None:
    """The branch and commit before the last update, to go back."""
    path = _state_path(config)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def apply(config, branch: str, checkout: bool, pull: bool, log, backup: bool = False,
          install: bool | None = None, root: Path | None = None) -> bool:
    """Switch to ``branch`` and/or fast-forward it to the remote. Returns True when the code
    changed (a restart is then needed). ``log`` receives each step, in French."""
    root = root or ROOT
    branch = _checked(root, branch)
    state = status(root)
    if state.dirty:
        raise UpdateError("Des fichiers ont été modifiés sur le serveur ("
                          + ", ".join(state.dirty[:5]) + ") : rien n’est fait pour ne pas les écraser.")
    switching = checkout and branch != state.branch
    if not switching and branch != state.branch:
        raise UpdateError("Pour récupérer une autre branche que la branche en cours, cochez « Passer sur cette branche ».")
    if not switching and not pull:
        raise UpdateError("Rien à faire : cochez « Passer sur cette branche » ou « Mettre à jour ».")
    before = git(root, "rev-parse", "HEAD")
    if backup:
        from app.services import backups

        log("Sauvegarde de la base et des fichiers…")
        if backups.run_backup(config) is None:
            raise UpdateError("Une sauvegarde est déjà en cours : réessayez dans un instant.")
        log("Sauvegarde terminée.")
    if switching:
        log(f"Passage sur la branche {branch}…")
        local = git(root, "for-each-ref", "--format=%(refname)", f"refs/heads/{branch}")
        if local:
            git(root, "checkout", branch)
        else:
            git(root, "checkout", "--track", "-b", branch, f"{REMOTE}/{branch}")
    if pull:
        log(f"Mise à jour depuis {REMOTE}/{branch}…")
        try:
            git(root, "merge", "--ff-only", f"{REMOTE}/{branch}")
        except UpdateError as exc:
            if switching:
                git(root, "checkout", state.branch)
            raise UpdateError("La branche locale a des commits absents du dépôt distant : seule une avance "
                              "rapide est faite, rien n’a changé.") from exc
    after = git(root, "rev-parse", "HEAD")
    if after == before:
        log("Déjà à jour : le code n’a pas changé.")
        return False
    changed = git(root, "diff", "--name-only", before, after).splitlines()
    _state_path(config).write_text(json.dumps({
        "branch": state.branch, "commit": before, "at": datetime.now().isoformat(timespec="seconds"),
    }), encoding="utf-8")
    if install or (install is None and "requirements.txt" in changed):
        log("Installation des dépendances (cela peut prendre quelques minutes)…")
        _pip(root)
    log("Vérification que l’application démarre…")
    _check_import(root)
    log(f"Code à jour : {git(root, 'log', '-1', '--format=%h %s')}")
    return True


def rollback(config, log, root: Path | None = None) -> bool:
    """Go back to the branch and commit kept before the last update."""
    root = root or ROOT
    saved = previous(config)
    if not saved:
        raise UpdateError("Aucune version précédente connue.")
    if status(root).dirty:
        raise UpdateError("Des fichiers ont été modifiés sur le serveur : retour arrière refusé.")
    commit = git(root, "rev-parse", "--verify", f"{saved['commit']}^{{commit}}")
    current = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    log(f"Retour à la branche {saved['branch']}, version {commit[:7]}…")
    if saved["branch"] != current:
        git(root, "checkout", saved["branch"])
    git(root, "reset", "--keep", commit)
    _state_path(config).unlink(missing_ok=True)
    log("Vérification que l’application démarre…")
    _check_import(root)
    log("Les migrations déjà faites sur la base ne sont pas annulées : en cas de souci, restaurez la sauvegarde.")
    return True


def _pip(root: Path) -> None:
    try:
        done = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "-r", "requirements.txt"],
                              cwd=root, capture_output=True, text=True, timeout=1800, check=False)
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("Installation des dépendances : délai dépassé.") from exc
    if done.returncode != 0:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise UpdateError("Installation des dépendances échouée : " + (lines[-1] if lines else "erreur inconnue"))


def _check_import(root: Path) -> None:
    """Import the new code in a separate process: a broken update is caught before the restart."""
    if not (root / "app" / "main.py").exists():
        return
    try:
        done = subprocess.run([sys.executable, "-c", "import app.main"], cwd=root, capture_output=True,
                              text=True, timeout=120, check=False,
                              env={**os.environ, "LIBRARY_SCAN_ON_STARTUP": "0"})
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("La nouvelle version ne se charge pas (délai dépassé).") from exc
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        raise UpdateError("La nouvelle version ne se charge pas : " + (lines[-1] if lines else "erreur inconnue")
                          + ". Revenez à la version précédente avant de redémarrer.")


# ------------------------------------------------------------ watching for news

WATCH_FILE = "update-watch.json"


def _watch_path(config) -> Path:
    return Path(config.data_dir) / WATCH_FILE


def watch_state(config) -> dict:
    """``seen``: the last tip of each remote branch already looked at (notified once);
    ``news``: the branches with commits the running version lacks, until ignored or applied."""
    try:
        state = json.loads(_watch_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save_watch(config, state: dict) -> None:
    path = _watch_path(config)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def remote_heads(root: Path | None = None) -> dict[str, str]:
    """{branch: commit} of every branch of the remote, as last fetched."""
    root = root or ROOT
    prefix = f"refs/remotes/{REMOTE}/"
    heads = {}
    for line in git(root, "for-each-ref", "--format=%(refname) %(objectname)", prefix).splitlines():
        name, _, sha = line.partition(" ")
        if name.startswith(prefix) and name != prefix + "HEAD":
            heads[name[len(prefix):]] = sha
    return heads


def check_news(config, root: Path | None = None, fetch_first: bool = True) -> list[dict]:
    """Fetch every branch, then list the ones whose tip is new since the last check and that
    bring commits the running version lacks. Each new tip is reported once: it is not
    reported again, whatever the administrator does, until another commit arrives. The first
    check only takes note of the branches (nothing to report). Returns what is new."""
    root = root or ROOT
    if fetch_first:
        fetch(root)
    state = watch_state(config)
    first = "seen" not in state
    seen, news = state.setdefault("seen", {}), state.setdefault("news", {})
    heads = remote_heads(root)
    fresh = []
    for branch, sha in sorted(heads.items()):
        if seen.get(branch) == sha:
            continue
        seen[branch] = sha
        ahead = int(git(root, "rev-list", "--count", f"HEAD..{sha}"))
        if first or not ahead:
            continue
        item = {"branch": branch, "sha": sha[:7], "ahead": ahead, "subject": git(root, "log", "-1", "--format=%s", sha),
                "at": datetime.now().isoformat(timespec="seconds"), "shown": False}
        news[branch] = item
        fresh.append(item)
    for branch in list(seen):
        if branch not in heads:  # deleted on the remote
            seen.pop(branch)
            news.pop(branch, None)
    for branch in list(news):  # applied since: nothing new any more
        if branch in heads and not int(git(root, "rev-list", "--count", f"HEAD..{heads[branch]}")):
            news.pop(branch)
    state["checked_at"] = datetime.now().isoformat(timespec="seconds")
    _save_watch(config, state)
    return fresh


def news(config) -> list[dict]:
    return sorted(watch_state(config).get("news", {}).values(), key=lambda item: item["branch"])


def take_notice(config) -> list[dict]:
    """The news not shown yet, marked as shown: the banner appears once, then only the menu
    keeps a count until the administrator ignores them or updates."""
    state = watch_state(config)
    fresh = [item for item in state.get("news", {}).values() if not item.get("shown")]
    if fresh:
        for item in fresh:
            item["shown"] = True
        _save_watch(config, state)
    return sorted(fresh, key=lambda item: item["branch"])


def dismiss(config) -> None:
    """« Ignorer »: forget the news (the same commits are never reported again)."""
    state = watch_state(config)
    if state.get("news"):
        state["news"] = {}
        _save_watch(config, state)


def _notify_admin(engine, config, fresh: list[dict]) -> None:
    from sqlmodel import Session  # noqa: PLC0415

    from app.services import push  # noqa: PLC0415
    from app.services.users import admin_user  # noqa: PLC0415

    with Session(engine) as session:
        admin = admin_user(session, config.admin_username)
        if admin is None:
            return
        names = ", ".join(f"{item['branch']} ({item['ahead']})" for item in fresh)
        push.notify_user(session, config, admin.id, "Mise à jour disponible",
                         f"Nouveautés sur {names} : {fresh[0]['subject']}", "/settings/updates")


_watch_stop: threading.Event | None = None
_watch_thread: threading.Thread | None = None


def start_update_watcher(engine, config, root: Path | None = None) -> None:
    """Every APP_UPDATE_CHECK_SEC seconds (30 by default), when updating from the interface is
    on: fetch and tell the administrator about new commits on any branch."""
    global _watch_stop, _watch_thread
    root = root or ROOT
    if (not config.self_update or not config.admin_username or not config.update_check_sec
            or not is_repository(root) or (_watch_thread is not None and _watch_thread.is_alive())):
        return
    _watch_stop = threading.Event()
    stop = _watch_stop

    def loop() -> None:
        failures = 0
        while not stop.wait(config.update_check_sec * min(2 ** failures, 20)):  # slower while it fails
            job = current_job()
            if job is not None and job.running:
                continue  # never fetch while an update is applied
            try:
                fresh = check_news(config, root)
                failures = 0
            except UpdateError as exc:
                failures += 1
                if failures == 1:
                    logger.warning("update check failed: %s", exc)
                continue
            except Exception:
                logger.exception("update check failed")
                continue
            if fresh:
                try:
                    _notify_admin(engine, config, fresh)
                except Exception:
                    logger.exception("update notification failed")

    _watch_thread = threading.Thread(target=loop, name="update-watch", daemon=True)
    _watch_thread.start()


def stop_update_watcher() -> None:
    global _watch_stop, _watch_thread
    if _watch_stop is not None:
        _watch_stop.set()
    if _watch_thread is not None:
        _watch_thread.join(timeout=2)
    _watch_stop = _watch_thread = None


# ------------------------------------------------------------------ background job


@dataclass
class Job:
    action: str
    started: datetime
    lines: list[str] = field(default_factory=list)
    running: bool = True
    ok: bool | None = None
    changed: bool = False
    restarting: bool = False

    def log(self, text: str) -> None:
        self.lines.append(f"{datetime.now():%H:%M:%S} {text}")


_job: Job | None = None
_lock = threading.Lock()


def current_job() -> Job | None:
    return _job


def start(action: str, work, restart: bool) -> Job:
    """Run ``work(log) -> bool`` in a thread; refuse when another update runs."""
    global _job
    with _lock:
        if _job is not None and _job.running:
            raise UpdateError("Une mise à jour est déjà en cours.")
        job = Job(action=action, started=datetime.now())
        _job = job

    def run():
        try:
            job.changed = bool(work(job.log))
            job.ok = True
            if job.changed and restart and under_systemd():
                job.log("Redémarrage du service…")
                job.restarting = True
                request_restart()
            elif job.changed:
                job.log("Redémarrez le service à la main pour utiliser la nouvelle version.")
        except UpdateError as exc:
            job.ok = False
            job.log(str(exc))
        except Exception as exc:  # noqa: BLE001 - shown to the administrator, never a crash
            job.ok = False
            job.log(f"Erreur inattendue : {exc}")
        finally:
            job.running = False

    threading.Thread(target=run, name="self-update", daemon=True).start()
    return job


def request_restart(delay: float = 1.0) -> None:
    """Stop the server gracefully; the lifespan ends with ``exit_if_restarting``."""
    global _restart_requested
    _restart_requested = True

    def stop():
        time.sleep(delay)  # let the page receive its answer
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=stop, name="self-update-restart", daemon=True).start()


def exit_if_restarting() -> None:
    """Called at the very end of the shutdown: a non-zero exit makes systemd start us again."""
    if _restart_requested:
        os._exit(RESTART_EXIT_CODE)

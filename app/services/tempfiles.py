"""Temporary files of the application (uploads being received, archives).

Starlette spools every uploaded file to a temporary file before the route
reads it. By default that is /tmp, which is a RAM disk on recent Raspberry Pi
OS: a multi-gigabyte upload would fill the memory (and count against the
service MemoryMax). The application points Python's temporary directory to
settings.tmp_path instead (APP_TMP_DIR, default APP_DATA_DIR/tmp).
"""

import logging
import tempfile
import time
from pathlib import Path

logger = logging.getLogger(__name__)
STALE_AFTER_SEC = 24 * 3600


def use_temp_dir(directory: Path, now: float | None = None) -> int:
    """Make ``directory`` the default temporary directory and remove the files
    a crash left there (older than a day). Returns the number removed."""
    directory.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(directory)
    limit = (now or time.time()) - STALE_AFTER_SEC
    removed = 0
    for path in directory.iterdir():
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_mtime < limit:
                path.unlink()
                removed += 1
        except OSError as exc:
            logger.warning("Could not remove the stale temporary file %s: %s", path.name, exc)
    return removed

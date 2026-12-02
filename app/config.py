import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    max_upload_size_bytes: int
    max_json_import_size_bytes: int = 5 * 1024 * 1024
    version: str = "dev"
    fts_enabled: bool = True
    fts_index_sensitive: bool = False
    fts_max_pages: int = 30
    fts_max_chars: int = 100_000
    sql_echo: bool = False

    @property
    def database_path(self) -> Path:
        return self.data_dir / "app.db"


def load_settings() -> Settings:
    data_dir = Path(os.getenv("APP_DATA_DIR", "./data")).expanduser().resolve()
    try:
        port = int(os.getenv("APP_PORT", "8000"))
    except ValueError as exc:
        raise ValueError("APP_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ValueError("APP_PORT must be between 1 and 65535")
    host = os.getenv("APP_HOST", "127.0.0.1").strip()
    if not host:
        raise ValueError("APP_HOST cannot be empty")
    try:
        max_upload_size_mb = int(os.getenv("APP_MAX_UPLOAD_SIZE_MB", "100"))
    except ValueError as exc:
        raise ValueError("APP_MAX_UPLOAD_SIZE_MB must be an integer") from exc
    if max_upload_size_mb < 1:
        raise ValueError("APP_MAX_UPLOAD_SIZE_MB must be at least 1")
    try:
        max_json_import_size_mb = int(os.getenv("APP_JSON_IMPORT_MAX_SIZE_MB", "5"))
    except ValueError as exc:
        raise ValueError("APP_JSON_IMPORT_MAX_SIZE_MB must be an integer") from exc
    if max_json_import_size_mb < 1 or max_json_import_size_mb > 50:
        raise ValueError("APP_JSON_IMPORT_MAX_SIZE_MB must be between 1 and 50")
    try:
        fts_max_pages = int(os.getenv("FTS_MAX_PAGES", "30"))
        fts_max_chars = int(os.getenv("FTS_MAX_CHARS", "100000"))
    except ValueError as exc:
        raise ValueError("FTS_MAX_PAGES and FTS_MAX_CHARS must be integers") from exc
    if fts_max_pages < 1 or fts_max_chars < 1:
        raise ValueError("FTS_MAX_PAGES and FTS_MAX_CHARS must be at least 1")

    def env_bool(name: str, default: bool) -> bool:
        value = os.getenv(name)
        if value is None:
            return default
        if value.strip().casefold() in {"1", "true", "yes", "on"}:
            return True
        if value.strip().casefold() in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{name} must be a boolean value")

    for directory in (data_dir, data_dir / "files", data_dir / "thumbs"):
        directory.mkdir(parents=True, exist_ok=True)

    return Settings(
        data_dir=data_dir,
        host=host,
        port=port,
        max_upload_size_bytes=max_upload_size_mb * 1024 * 1024,
        max_json_import_size_bytes=max_json_import_size_mb * 1024 * 1024,
        version=os.getenv("APP_VERSION", "dev").strip() or "dev",
        fts_enabled=env_bool("FTS_ENABLED", True),
        fts_index_sensitive=env_bool("FTS_INDEX_SENSITIVE", False),
        fts_max_pages=fts_max_pages,
        fts_max_chars=fts_max_chars,
        sql_echo=env_bool("APP_SQL_ECHO", False),
    )


settings = load_settings()

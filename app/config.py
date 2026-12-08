import os
from dataclasses import dataclass
from pathlib import Path

from app import __version__


def _version() -> str:
    """APP_VERSION when set (other than the old « dev » default), else the release."""
    value = os.getenv("APP_VERSION", "").strip()
    return value if value and value != "dev" else __version__


def validate_library_path(data_dir: Path, library_dir: Path) -> None:
    data_dir = Path(data_dir).expanduser().resolve()
    library_dir = Path(library_dir).expanduser().resolve()
    thumbs_dir = (data_dir / "thumbs").resolve()
    trash_dir = (data_dir / "trash").resolve()
    database_path = (data_dir / "app.db").resolve()
    if (
        library_dir == thumbs_dir
        or thumbs_dir in library_dir.parents
        or library_dir in thumbs_dir.parents
    ):
        raise ValueError("APP_LIBRARY_DIR and APP_DATA_DIR/thumbs must not overlap")
    if database_path == library_dir or library_dir in database_path.parents:
        raise ValueError("APP_LIBRARY_DIR must not contain the SQLite database")
    if (
        library_dir == trash_dir
        or trash_dir in library_dir.parents
        or library_dir in trash_dir.parents
    ):
        raise ValueError("APP_LIBRARY_DIR and APP_DATA_DIR/trash must not overlap")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    max_upload_size_bytes: int
    library_dir: Path | None = None
    max_json_import_size_bytes: int = 5 * 1024 * 1024
    version: str = __version__
    fts_enabled: bool = True
    fts_index_sensitive: bool = False
    fts_max_pages: int = 30
    fts_max_chars: int = 100_000
    sql_echo: bool = False
    library_scan_on_startup: bool = True
    library_scan_interval_min: int = 0
    library_scan_nice: bool = False
    trash_retention_days: int = 30
    call_import_dir: Path | None = None
    call_import_max_bytes: int = 20 * 1024 * 1024
    call_import_auto: bool = False
    call_import_poll_sec: int = 60
    call_import_columns: str = "number,date,duration,type,name"
    mail_attachment_max_bytes: int = 25 * 1024 * 1024
    mail_timeout_sec: int = 30
    gmail_account_index: int = 0
    mail_sync_interval_min: int = 0
    caldav_sync_interval_min: int = 0
    caldav_timeout_sec: int = 20
    tmp_dir: Path | None = None
    backup_dir: Path | None = None
    backup_retain: int = 7
    backup_hour: int = 3
    backup_passphrase: str | None = None
    privacy_retention_years: int = 5
    notify_hour: int = 8
    push_contact: str = "mailto:noreply@example.com"
    admin_username: str = ""
    self_update: bool = False
    update_check_sec: int = 30
    demo_mode: bool = False
    demo_enabled: bool = True
    demo_dir: Path | None = None
    demo_idle_min: int = 20

    @property
    def database_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def library_path(self) -> Path:
        return self.library_dir or self.data_dir / "library"

    @property
    def demo_path(self) -> Path:
        """Where the demo offered on the sign-in page keeps its own data (never backed up)."""
        return self.demo_dir or self.data_dir / "demo"

    @property
    def tmp_path(self) -> Path:
        """Where uploads are spooled while they are received (not /tmp, which
        may live in RAM and count against the service memory limit)."""
        return self.tmp_dir or self.data_dir / "tmp"


def load_settings() -> Settings:
    data_dir = Path(os.getenv("APP_DATA_DIR", "./data")).expanduser().resolve()
    library_override = os.getenv("APP_LIBRARY_DIR")
    library_dir = (
        Path(library_override).expanduser().resolve()
        if library_override
        else data_dir / "library"
    )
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

    try:
        library_scan_interval_min = int(os.getenv("LIBRARY_SCAN_INTERVAL_MIN", "0"))
        trash_retention_days = int(os.getenv("TRASH_RETENTION_DAYS", "30"))
    except ValueError as exc:
        raise ValueError(
            "LIBRARY_SCAN_INTERVAL_MIN and TRASH_RETENTION_DAYS must be integers"
        ) from exc
    if library_scan_interval_min < 0:
        raise ValueError("LIBRARY_SCAN_INTERVAL_MIN cannot be negative")
    if trash_retention_days < 1:
        raise ValueError("TRASH_RETENTION_DAYS must be at least 1")

    call_import_override = os.getenv("CALL_IMPORT_DIR", "").strip()
    call_import_dir = (
        Path(call_import_override).expanduser().resolve() if call_import_override else None
    )
    try:
        call_import_max_mb = int(os.getenv("CALL_IMPORT_MAX_MB", "20"))
        call_import_poll_sec = int(os.getenv("CALL_IMPORT_POLL_SEC", "60"))
        mail_attachment_max_mb = int(os.getenv("MAIL_ATTACHMENT_MAX_MB", "25"))
        mail_timeout_sec = int(os.getenv("MAIL_TIMEOUT_SEC", "30"))
        gmail_account_index = int(os.getenv("GMAIL_ACCOUNT_INDEX", "0"))
        mail_sync_interval_min = int(os.getenv("MAIL_SYNC_INTERVAL_MIN", "60"))
        caldav_sync_interval_min = int(os.getenv("CALDAV_SYNC_INTERVAL_MIN", "15"))
        caldav_timeout_sec = int(os.getenv("CALDAV_TIMEOUT_SEC", "20"))
    except ValueError as exc:
        raise ValueError(
            "CALL_IMPORT_MAX_MB, CALL_IMPORT_POLL_SEC, MAIL_ATTACHMENT_MAX_MB, "
            "MAIL_TIMEOUT_SEC, GMAIL_ACCOUNT_INDEX, MAIL_SYNC_INTERVAL_MIN, CALDAV_SYNC_INTERVAL_MIN "
            "and CALDAV_TIMEOUT_SEC must be integers"
        ) from exc
    if mail_sync_interval_min != 0 and not 5 <= mail_sync_interval_min <= 1440:
        raise ValueError("MAIL_SYNC_INTERVAL_MIN must be 0 (off) or between 5 and 1440")
    if caldav_sync_interval_min != 0 and not 5 <= caldav_sync_interval_min <= 1440:
        raise ValueError("CALDAV_SYNC_INTERVAL_MIN must be 0 (off) or between 5 and 1440")
    if not 5 <= caldav_timeout_sec <= 120:
        raise ValueError("CALDAV_TIMEOUT_SEC must be between 5 and 120")
    if not 1 <= call_import_max_mb <= 500:
        raise ValueError(
            f"CALL_IMPORT_MAX_MB must be between 1 and 500 (got {call_import_max_mb}); "
            "it only limits the phone call CSV files"
        )
    if not 1 <= mail_attachment_max_mb <= 200:
        raise ValueError(
            f"MAIL_ATTACHMENT_MAX_MB must be between 1 and 200 (got {mail_attachment_max_mb}); "
            "it only limits e-mail attachments, which are read in memory. "
            "The size of uploaded documents is APP_MAX_UPLOAD_SIZE_MB"
        )
    if call_import_poll_sec < 10 or mail_timeout_sec < 5 or gmail_account_index < 0:
        raise ValueError("CALL_IMPORT_POLL_SEC, MAIL_TIMEOUT_SEC or GMAIL_ACCOUNT_INDEX invalid")

    backup_override = os.getenv("APP_BACKUP_DIR", "").strip()
    backup_dir = Path(backup_override).expanduser().resolve() if backup_override else None
    try:
        backup_retain = int(os.getenv("BACKUP_RETAIN", "7"))
        backup_hour = int(os.getenv("BACKUP_HOUR", "3"))
    except ValueError as exc:
        raise ValueError("BACKUP_RETAIN and BACKUP_HOUR must be integers") from exc
    if not 1 <= backup_retain <= 365:
        raise ValueError("BACKUP_RETAIN must be between 1 and 365")
    try:
        privacy_retention_years = int(os.getenv("PRIVACY_RETENTION_YEARS", "5"))
    except ValueError as exc:
        raise ValueError("PRIVACY_RETENTION_YEARS must be an integer") from exc
    if not 1 <= privacy_retention_years <= 30:
        raise ValueError("PRIVACY_RETENTION_YEARS must be between 1 and 30")
    if not -1 <= backup_hour <= 23:
        raise ValueError("BACKUP_HOUR must be -1 (no automatic backup) or between 0 and 23")
    try:
        notify_hour = int(os.getenv("NOTIFY_HOUR", "8"))
    except ValueError as exc:
        raise ValueError("NOTIFY_HOUR must be an integer") from exc
    if not -1 <= notify_hour <= 23:
        raise ValueError("NOTIFY_HOUR must be -1 (no daily notification) or between 0 and 23")
    try:
        update_check_sec = int(os.getenv("APP_UPDATE_CHECK_SEC", "30"))
    except ValueError as exc:
        raise ValueError("APP_UPDATE_CHECK_SEC must be an integer") from exc
    if update_check_sec != 0 and not 10 <= update_check_sec <= 86400:
        raise ValueError("APP_UPDATE_CHECK_SEC must be 0 (no check) or between 10 and 86400")
    try:
        demo_idle_min = int(os.getenv("DEMO_IDLE_MIN", "20"))
    except ValueError as exc:
        raise ValueError("DEMO_IDLE_MIN must be an integer") from exc
    if not 0 <= demo_idle_min <= 1440:
        raise ValueError("DEMO_IDLE_MIN must be 0 (never stop) or between 1 and 1440")
    push_contact = os.getenv("PUSH_CONTACT", "").strip() or "mailto:noreply@example.com"
    if not push_contact.startswith(("mailto:", "https://")):
        raise ValueError("PUSH_CONTACT must start with mailto: or https://")

    trash_dir = (data_dir / "trash").resolve()
    validate_library_path(data_dir, library_dir)
    tmp_override = os.getenv("APP_TMP_DIR", "").strip()
    tmp_dir = Path(tmp_override).expanduser().resolve() if tmp_override else None
    upload_tmp = tmp_dir or data_dir / "tmp"
    if upload_tmp == library_dir or upload_tmp.is_relative_to(library_dir) or library_dir.is_relative_to(upload_tmp):
        raise ValueError("APP_TMP_DIR must not be inside APP_LIBRARY_DIR (or contain it)")

    for directory in (data_dir, data_dir / "thumbs", trash_dir, library_dir, upload_tmp):
        directory.mkdir(parents=True, exist_ok=True)

    return Settings(
        data_dir=data_dir,
        library_dir=Path(library_override).expanduser().resolve()
        if library_override
        else None,
        host=host,
        port=port,
        max_upload_size_bytes=max_upload_size_mb * 1024 * 1024,
        max_json_import_size_bytes=max_json_import_size_mb * 1024 * 1024,
        version=_version(),
        fts_enabled=env_bool("FTS_ENABLED", True),
        fts_index_sensitive=env_bool("FTS_INDEX_SENSITIVE", False),
        fts_max_pages=fts_max_pages,
        fts_max_chars=fts_max_chars,
        sql_echo=env_bool("APP_SQL_ECHO", False),
        library_scan_on_startup=env_bool("LIBRARY_SCAN_ON_STARTUP", True),
        library_scan_interval_min=library_scan_interval_min,
        library_scan_nice=env_bool("LIBRARY_SCAN_NICE", False),
        trash_retention_days=trash_retention_days,
        call_import_dir=call_import_dir,
        call_import_max_bytes=call_import_max_mb * 1024 * 1024,
        call_import_auto=env_bool("CALL_IMPORT_AUTO", False),
        call_import_poll_sec=call_import_poll_sec,
        call_import_columns=os.getenv("CALL_IMPORT_COLUMNS", "number,date,duration,type,name"),
        mail_attachment_max_bytes=mail_attachment_max_mb * 1024 * 1024,
        mail_timeout_sec=mail_timeout_sec,
        gmail_account_index=gmail_account_index,
        mail_sync_interval_min=mail_sync_interval_min,
        caldav_sync_interval_min=caldav_sync_interval_min,
        caldav_timeout_sec=caldav_timeout_sec,
        tmp_dir=tmp_dir,
        backup_dir=backup_dir,
        backup_retain=backup_retain,
        backup_hour=backup_hour,
        backup_passphrase=os.getenv("APP_BACKUP_PASSPHRASE", "") or None,
        privacy_retention_years=privacy_retention_years,
        notify_hour=notify_hour,
        push_contact=push_contact,
        admin_username=os.getenv("ADMIN_USERNAME", "").strip(),
        self_update=env_bool("APP_SELF_UPDATE", False),
        update_check_sec=update_check_sec,
        demo_mode=env_bool("DEMO_MODE", False),
        demo_enabled=env_bool("DEMO_ENABLED", True) and not env_bool("DEMO_MODE", False),
        demo_dir=Path(os.getenv("DEMO_DIR")).expanduser().resolve() if os.getenv("DEMO_DIR", "").strip() else None,
        demo_idle_min=demo_idle_min,
    )


settings = load_settings()

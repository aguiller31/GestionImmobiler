import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int
    max_upload_size_bytes: int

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

    for directory in (data_dir, data_dir / "files", data_dir / "thumbs"):
        directory.mkdir(parents=True, exist_ok=True)

    return Settings(
        data_dir=data_dir,
        host=host,
        port=port,
        max_upload_size_bytes=max_upload_size_mb * 1024 * 1024,
    )


settings = load_settings()

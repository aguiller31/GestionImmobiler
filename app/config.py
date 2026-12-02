import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    host: str
    port: int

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

    for directory in (data_dir, data_dir / "files", data_dir / "thumbs"):
        directory.mkdir(parents=True, exist_ok=True)

    return Settings(
        data_dir=data_dir,
        host=host,
        port=port,
    )


settings = load_settings()

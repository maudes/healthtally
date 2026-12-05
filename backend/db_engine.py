# Builds the SQLAlchemy engine from the user's settings file.
#   env        -> DATABASE_URL from .env.<ENV> (Phase 1 behaviour)
#   sqlite     -> plain SQLite file chosen in the settings file
#   sqlcipher  -> same, encrypted; needs a 32 byte key from the passphrase
from pathlib import Path
from typing import Optional

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from backend.config.app_config import ROOT, AppConfig


class EncryptionUnavailable(Exception):
    """SQLCipher is not installed (uv sync --extra encrypted)."""


class DatabaseLocked(Exception):
    """An encrypted database cannot be opened without its key."""


def database_path(config: AppConfig) -> Path:
    path = Path(config.data_storage.path)
    return path if path.is_absolute() else ROOT / path


def needs_key(config: AppConfig) -> bool:
    return config.data_storage.engine == "sqlcipher"


def resolve_url(config: AppConfig, env_url: str) -> str:
    """The database URL, without any key. SQLCipher uses a plain sqlite URL
    because the key is applied when each connection opens."""
    if config.data_storage.engine == "env":
        return env_url
    return f"sqlite:///{database_path(config)}"


def _sqlcipher_engine(path: Path, key: bytes) -> Engine:
    try:
        from sqlcipher3 import dbapi2 as sqlcipher
    except ImportError as exc:
        raise EncryptionUnavailable(
            "SQLCipher is not installed. Run: uv sync --extra encrypted"
        ) from exc

    # A raw key skips SQLCipher's own key derivation (we derive it from the
    # passphrase with Argon2id), and the hex form cannot inject SQL
    pragma = f"PRAGMA key = \"x'{key.hex()}'\""
    path.parent.mkdir(parents=True, exist_ok=True)

    def connect():
        conn = sqlcipher.connect(str(path), check_same_thread=False)
        conn.execute(pragma)
        return conn

    engine = create_engine("sqlite://", creator=connect)
    # Fail now on a wrong key, not later on the first query
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("SELECT count(*) FROM sqlite_master")
    except Exception as exc:
        engine.dispose()
        raise DatabaseLocked("Wrong key or not an encrypted database") from exc
    return engine


def build_engine(
    config: AppConfig, env_url: str, key: Optional[bytes] = None
) -> Engine:
    if needs_key(config):
        if key is None:
            raise DatabaseLocked("Encrypted database needs its key")
        if len(key) != 32:
            raise ValueError("The database key must be 32 bytes")
        return _sqlcipher_engine(database_path(config), key)

    url = resolve_url(config, env_url)
    if url.startswith("sqlite"):
        path = database_path(config) if config.data_storage.engine != "env" else None
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        return create_engine(url, connect_args={"check_same_thread": False})
    return create_engine(url)

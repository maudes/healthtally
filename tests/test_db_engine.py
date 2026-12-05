# Engine selection from the settings file, plain and encrypted
import sys

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import text

from backend import db as app_db
from backend import db_engine
from backend.config.app_config import AppConfig, DataStorageConfig
from backend.db_engine import (
    DatabaseLocked,
    EncryptionUnavailable,
    build_engine,
    resolve_url,
)

KEY = bytes(range(32))
OTHER_KEY = bytes(range(1, 33))


def config_for(tmp_path, engine):
    return AppConfig(
        data_storage=DataStorageConfig(
            engine=engine, path=str(tmp_path / "data" / "app.db")
        )
    )


def test_env_engine_keeps_database_url(tmp_path):
    cfg = AppConfig()
    assert resolve_url(cfg, "postgresql://u@h/db") == "postgresql://u@h/db"


def test_sqlite_engine_uses_the_settings_path(tmp_path):
    cfg = config_for(tmp_path, "sqlite")
    assert resolve_url(cfg, "postgresql://ignored") == (
        f"sqlite:///{tmp_path}/data/app.db"
    )
    engine = build_engine(cfg, "postgresql://ignored")
    with engine.connect() as conn:
        conn.execute(text("CREATE TABLE t (a INTEGER)"))
    assert (tmp_path / "data" / "app.db").exists()  # folder was created
    engine.dispose()


def test_relative_path_is_inside_the_project():
    cfg = AppConfig(data_storage=DataStorageConfig(engine="sqlite"))
    assert db_engine.database_path(cfg) == db_engine.ROOT / "data" / "healthtally.db"


def test_encrypted_engine_needs_a_key(tmp_path):
    cfg = config_for(tmp_path, "sqlcipher")
    with pytest.raises(DatabaseLocked):
        build_engine(cfg, "")
    with pytest.raises(ValueError):
        build_engine(cfg, "", key=b"short")


def test_encrypted_file_is_unreadable_without_the_key(tmp_path):
    pytest.importorskip("sqlcipher3")
    cfg = config_for(tmp_path, "sqlcipher")
    engine = build_engine(cfg, "", KEY)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE secret (note TEXT)"))
        conn.execute(text("INSERT INTO secret VALUES ('blood pressure')"))
    engine.dispose()

    raw = (tmp_path / "data" / "app.db").read_bytes()
    assert not raw.startswith(b"SQLite format 3")
    assert b"blood pressure" not in raw

    # Right key reads it back, wrong key is refused
    again = build_engine(cfg, "", KEY)
    with again.connect() as conn:
        assert conn.execute(text("SELECT note FROM secret")).scalar() == (
            "blood pressure"
        )
    again.dispose()
    with pytest.raises(DatabaseLocked):
        build_engine(cfg, "", OTHER_KEY)


def test_missing_sqlcipher_gives_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "sqlcipher3", None)  # import fails
    with pytest.raises(EncryptionUnavailable):
        build_engine(config_for(tmp_path, "sqlcipher"), "", KEY)


def test_unlock_and_lock(tmp_path, monkeypatch):
    pytest.importorskip("sqlcipher3")
    from backend.config import app_config

    monkeypatch.setattr(app_config, "_cached", config_for(tmp_path, "sqlcipher"))
    monkeypatch.setattr(app_db, "engine", None)
    monkeypatch.setattr(app_db, "SessionLocal", app_db.sessionmaker())

    assert app_db.is_locked()
    with pytest.raises(HTTPException) as err:
        next(app_db.get_db())
    assert err.value.status_code == 423

    with pytest.raises(DatabaseLocked):
        app_db.unlock(None)

    app_db.unlock(KEY)
    assert not app_db.is_locked()
    session = next(app_db.get_db())
    assert session.execute(text("SELECT 1")).scalar() == 1
    session.close()

    app_db.lock()
    assert app_db.is_locked()
    with pytest.raises(HTTPException):
        next(app_db.get_db())


def test_migrations_run_on_an_encrypted_database(tmp_path, monkeypatch):
    pytest.importorskip("sqlcipher3")
    cfg = config_for(tmp_path, "sqlcipher")
    engine = build_engine(cfg, "", KEY)

    root = db_engine.ROOT
    alembic_cfg = Config(str(root / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(root / "backend" / "alembic"))
    with engine.begin() as conn:
        alembic_cfg.attributes["connection"] = conn
        command.upgrade(alembic_cfg, "head")

    with engine.connect() as conn:
        tables = {
            r[0]
            for r in conn.execute(text("SELECT name FROM sqlite_master"))
        }
    assert {"user", "vital_sign", "alembic_version"} <= tables
    engine.dispose()

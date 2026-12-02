# The Alembic migrations must build the same schema as the ORM models
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, text

from backend.config.settings import settings
from backend.models.umixin import Base

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "backend" / "alembic.ini"
FIRST_REVISION = "ead1845a6a6e"


@pytest.fixture()
def migrate(tmp_path, monkeypatch):
    """Run Alembic against a throwaway SQLite file.

    Returns (alembic config, engine). env.py reads settings.DATABASE_URL,
    so pointing it at the temp file keeps the real databases untouched.
    """
    url = f"sqlite:///{tmp_path / 'migrate.db'}"
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    engine = create_engine(url)
    yield Config(str(ALEMBIC_INI)), engine
    engine.dispose()


def test_migrations_match_the_models(migrate):
    config, engine = migrate
    command.upgrade(config, "head")

    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"compare_type": False}
        )
        differences = compare_metadata(context, Base.metadata)

    assert differences == []


def test_upgrade_keeps_existing_rows(migrate):
    config, engine = migrate
    command.upgrade(config, FIRST_REVISION)

    stamp = "2025-01-01 00:00:00"
    with engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO user (id, email, created_at, updated_at) "
            f"VALUES ('u1', 'old@example.com', '{stamp}', '{stamp}')"
        ))
        connection.execute(text(
            "INSERT INTO vital_sign (id, systolic_bp, diastolic_bp, "
            "heart_rate, user_id, created_at, updated_at) "
            f"VALUES ('v1', 120, 80, 70, 'u1', '{stamp}', '{stamp}')"
        ))

    command.upgrade(config, "head")

    with engine.begin() as connection:
        old = connection.execute(text(
            "SELECT systolic_bp, diastolic_bp, heart_rate FROM vital_sign "
            "WHERE id = 'v1'"
        )).one()
        assert tuple(old) == (120, 80, 70)

        # Empty measurements are now accepted by the database
        connection.execute(text(
            "INSERT INTO vital_sign (id, user_id, created_at, updated_at) "
            f"VALUES ('v2', 'u1', '{stamp}', '{stamp}')"
        ))


def test_downgrade_and_upgrade_again(migrate):
    config, engine = migrate
    command.upgrade(config, "head")
    command.downgrade(config, "-1")

    with engine.connect() as connection:
        columns = {
            row[1]: row[3]  # name -> notnull flag
            for row in connection.execute(
                text("PRAGMA table_info(vital_sign)")
            )
        }
    assert columns["heart_rate"] == 1  # NOT NULL again

    command.upgrade(config, "head")

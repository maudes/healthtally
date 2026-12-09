from logging.config import fileConfig
from backend.models.umixin import Base
from dotenv import load_dotenv
import os

env = os.getenv("ENV", "development") 
# CLI with ENV=production or non -> default development
load_dotenv(f".env.{env}")

from sqlalchemy import engine_from_config
from sqlalchemy import create_engine
from sqlalchemy import pool
from alembic import context
from backend.config.settings import settings

from backend.config.app_config import get_config
from backend.db_engine import resolve_url

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    # Keep the app's own loggers (uvicorn access log) alive when migrating at startup
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
# target_metadata = None
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    # url = config.get_main_option("sqlalchemy.url")
    url = resolve_url(get_config(), settings.DATABASE_URL)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        # SQLite cannot ALTER a column in place; batch mode rebuilds the table
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # An encrypted database is migrated by the app after unlock, which hands
    # over its open connection
    shared = config.attributes.get("connection")
    if shared is not None:
        connectable = None
    else:
        url = resolve_url(get_config(), settings.DATABASE_URL)
        connectable = create_engine(url, poolclass=pool.NullPool)

    def run(connection):
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=False,
            compare_server_default=False,
            render_as_batch=True,
        )
        with context.begin_transaction():
            context.run_migrations()

    if shared is not None:
        run(shared)
        return

    with connectable.connect() as connection:
        run(connection)


"""
def run_migrations_online() -> None:
    "Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    "
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        with context.begin_transaction():
            context.run_migrations()
"""


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

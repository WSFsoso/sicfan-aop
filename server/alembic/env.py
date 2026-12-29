from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from hub.config import get_settings
from hub.database import Base
from hub import models  # noqa: F401

config = context.config
# Explicit sqlalchemy.url (set programmatically by hub.native) wins; otherwise
# fall back to the application settings loaded from .env / environment.
_configured_url = (config.get_main_option("sqlalchemy.url") or "").strip()
_database_url = _configured_url or get_settings().database_url
config.set_main_option("sqlalchemy.url", _database_url)
if config.config_file_name is not None:
    # Keep host-process loggers alive when migrations run in-process (hub.native).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = config.get_main_option("sqlalchemy.url")
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

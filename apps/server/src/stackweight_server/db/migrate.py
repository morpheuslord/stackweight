"""Run Alembic migrations from code, without an ``alembic.ini`` file."""

from __future__ import annotations

import asyncio
from importlib.resources import files

from alembic import command
from alembic.config import Config


def alembic_config(database_url: str) -> Config:
    """Return an Alembic configuration for the packaged migrations.

    Args:
        database_url: SQLAlchemy URL with the asyncpg driver.
    """
    config = Config()
    config.set_main_option("script_location", str(files("stackweight_server.db") / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return config


def upgrade(database_url: str, revision: str = "head") -> None:
    """Upgrade the database to ``revision``."""
    command.upgrade(alembic_config(database_url), revision)


def downgrade(database_url: str, revision: str) -> None:
    """Downgrade the database to ``revision``."""
    command.downgrade(alembic_config(database_url), revision)


async def upgrade_async(database_url: str, revision: str = "head") -> None:
    """Upgrade from inside a running event loop, in a worker thread."""
    await asyncio.to_thread(upgrade, database_url, revision)

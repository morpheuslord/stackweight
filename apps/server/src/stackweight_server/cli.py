"""``stackweight-server`` administration commands."""

from __future__ import annotations

import asyncio
from typing import Annotated

import typer
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from stackweight_server.auth.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordService,
)
from stackweight_server.db.migrate import upgrade
from stackweight_server.repositories.users import UserRepository
from stackweight_server.settings import Settings

app = typer.Typer(
    name="stackweight-server",
    help="Administer a Stackweight server.",
    no_args_is_help=True,
    add_completion=False,
)


def _settings() -> Settings:
    return Settings()


@app.command("migrate")
def migrate() -> None:
    """Upgrade the database to the newest schema."""
    upgrade(_settings().database_url_async)
    typer.echo("Database schema is up to date.")


async def _create_superadmin(settings: Settings, email: str, password_hash: str) -> bool:
    engine = create_async_engine(settings.database_url_async)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            users = UserRepository(db)
            if await users.get_by_email(email) is not None:
                return False
            await users.add(email, password_hash=password_hash, is_superadmin=True)
            await db.commit()
            return True
    finally:
        await engine.dispose()


@app.command("create-superadmin")
def create_superadmin(
    email: Annotated[str, typer.Option(help="Email address of the new administrator.")],
    password: Annotated[
        str,
        typer.Option(
            prompt=True,
            hide_input=True,
            confirmation_prompt=True,
            help="Read from a prompt when omitted. Avoid passing it on the command line.",
        ),
    ],
) -> None:
    """Create a user with instance administration rights."""
    if "@" not in email or len(email) > 320:
        raise typer.BadParameter("Enter an email address.", param_hint="--email")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise typer.BadParameter(
            f"Use {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.",
            param_hint="--password",
        )
    settings = _settings()
    password_hash = PasswordService().hash(password)
    if not asyncio.run(_create_superadmin(settings, email, password_hash)):
        typer.echo("A user with that email already exists.", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Created administrator {email}.")


def main() -> None:
    """Run the command line."""
    app()

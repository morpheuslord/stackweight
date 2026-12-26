"""``stackweight-server`` administration commands."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer
from dramatiq.errors import DramatiqError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from stackweight.pricing.snapshot_file import SnapshotCorrupt
from stackweight.providers import PRICED_PROVIDERS
from stackweight_server.auth.passwords import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    PasswordService,
)
from stackweight_server.db.migrate import upgrade
from stackweight_server.pricing.snapshot_service import (
    SnapshotRejected,
    SnapshotResult,
    SnapshotService,
)
from stackweight_server.repositories.users import UserRepository
from stackweight_server.settings import Settings

app = typer.Typer(
    name="stackweight-server",
    help="Administer a Stackweight server.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)


def _settings() -> Settings:
    return Settings()


@app.command("migrate")
def migrate() -> None:
    """Upgrade the database to the newest schema."""
    upgrade(_settings().database_url_async)
    typer.echo("Database schema is up to date.")


async def _create_superadmin(settings: Settings, email: str, password_hash: str) -> bool:
    engine = create_async_engine(settings.database_url_async, hide_parameters=True)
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


async def _reset_password(
    settings: Settings, email: str, password_hash: str | None
) -> tuple[str, str | None]:
    """Set a password or issue a reset link. Returns a status and the link, if one was made."""
    from redis.asyncio import Redis

    from stackweight_server.audit.service import AuditService
    from stackweight_server.auth.sessions import SessionStore
    from stackweight_server.services.password_reset import (
        can_reset,
        issue_reset_token,
        reset_link,
    )

    engine = create_async_engine(settings.database_url_async, hide_parameters=True)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            user = await UserRepository(db).get_by_email(email)
            if user is None:
                return "missing", None
            audit = AuditService(db)
            if password_hash is None:
                if not can_reset(user):
                    return "cannot_link", None
                token = await issue_reset_token(db, user, None)
                await audit.record(
                    None,
                    "password_reset.requested",
                    "user",
                    user.id,
                    org_id=None,
                    data={"via": "cli"},
                )
                await db.commit()
                return "linked", reset_link(str(settings.public_base_url), token)
            user.password_hash = password_hash
            await audit.record(
                None, "password_reset.completed", "user", user.id, org_id=None, data={"via": "cli"}
            )
            await db.commit()
            redis = Redis.from_url(str(settings.redis_url))
            try:
                await SessionStore(redis, settings).revoke_all(user.id)
            finally:
                await redis.aclose()
            return "disabled" if user.disabled_at is not None else "set", None
    finally:
        await engine.dispose()


@app.command("reset-password")
def reset_password(
    email: Annotated[str, typer.Option(help="Email address of the account.")],
    link: Annotated[
        bool,
        typer.Option(
            "--link",
            help="Print a one-time reset link (valid 30 minutes) instead of asking for a password.",
        ),
    ] = False,
) -> None:
    """Set a new password for an account and end its sessions, or print a reset link.

    For servers without mail, where "Forgot it?" cannot email a link. A second factor stays
    on.
    """
    if "@" not in email or len(email) > 320:
        raise typer.BadParameter("Enter an email address.", param_hint="--email")
    password_hash: str | None = None
    if not link:
        password = typer.prompt("New password", hide_input=True, confirmation_prompt=True)
        if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
            raise typer.BadParameter(
                f"Use {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters."
            )
        password_hash = PasswordService().hash(password)
    status, url = asyncio.run(_reset_password(_settings(), email, password_hash))
    if status == "missing":
        typer.echo("No account uses that email.", err=True)
        raise typer.Exit(code=1)
    if status == "cannot_link":
        typer.echo(
            "That account is disabled or signs in only with single sign-on, so a reset link "
            "would not work. Run the command without --link to set a password.",
            err=True,
        )
        raise typer.Exit(code=1)
    if status == "linked":
        typer.echo(f"Reset link for {email}, valid once for 30 minutes:\n{url}")
        return
    typer.echo(f"Set a new password for {email} and ended their sessions.")
    if status == "disabled":
        typer.echo("The account is disabled; enable it before they can sign in.")


pricing_app = typer.Typer(help="Load price snapshots.", no_args_is_help=True)
app.add_typer(pricing_app, name="pricing")


def _report(result: SnapshotResult) -> None:
    typer.echo(
        f"Activated {result.provider} snapshot {result.snapshot_id} with {result.row_count} "
        f"rows; removed {result.pruned} older snapshots."
    )


def _price_again(settings: Settings, provider: str) -> None:
    """Have the scans people watch worked out with the new prices, as after a pull in the app.

    The prices are in use either way, so a Redis that can't be reached is no failure.
    """
    from redis.exceptions import RedisError

    from stackweight_server.jobs.broker import JobQueue, create_broker

    try:
        JobQueue(create_broker(settings)).reprice_baselines(provider)
    except (RedisError, OSError, DramatiqError) as exc:
        typer.echo(
            f"The estimates were not queued to be worked out again ({type(exc).__name__}). "
            "Check REDIS_URL, then run this again or restart the scheduler.",
            err=True,
        )
        return
    typer.echo("The newest scans are worked out again with these prices.")


@pricing_app.command("import")
def pricing_import(
    path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="A snapshot .jsonl.gz file.")
    ],
    force: Annotated[bool, typer.Option(help="Skip the row count check.")] = False,
) -> None:
    """Import a snapshot file and make it the provider's active prices."""
    settings = _settings()
    service = SnapshotService(settings.database_url_sync, keep=settings.pricing_keep_snapshots)
    try:
        result = service.import_file(path, force=force)
    except (SnapshotCorrupt, SnapshotRejected) as exc:
        typer.echo(f"The snapshot was not imported: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _report(result)
    _price_again(settings, result.provider)


@pricing_app.command("refresh")
def pricing_refresh(
    provider: Annotated[str, typer.Argument(help="Whose prices, such as aws, cloudflare or neon.")],
    force: Annotated[bool, typer.Option(help="Skip the row count check.")] = False,
) -> None:
    """Download a provider's prices now, in this process, and activate them."""
    from stackweight_server.jobs.pricing_job import PricingNotConfigured, refresh_provider

    if provider not in PRICED_PROVIDERS:
        names = ", ".join(PRICED_PROVIDERS)
        raise typer.BadParameter(f"Use one of {names}.", param_hint="PROVIDER")
    try:
        settings = _settings()
        result = refresh_provider(settings, provider, force=force)
    except (SnapshotRejected, PricingNotConfigured) as exc:
        typer.echo(f"The prices were not refreshed: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    _report(result)
    _price_again(settings, result.provider)


mail_app = typer.Typer(help="Outgoing mail.", no_args_is_help=True)
app.add_typer(mail_app, name="mail")


@mail_app.command("test")
def mail_test(
    to: Annotated[str, typer.Option(help="Address to send the test message to.")],
) -> None:
    """Send a test message through the configured mail provider."""
    from stackweight_server.services.mailer import MailError, create_mailer

    if "@" not in to or len(to) > 320:
        raise typer.BadParameter("Enter an email address.", param_hint="--to")
    settings = _settings()
    mailer = create_mailer(settings)
    if not mailer.enabled:
        typer.echo("Mail is not configured. Set MAIL_PROVIDER and its settings.", err=True)
        raise typer.Exit(code=1)
    base = str(settings.public_base_url).rstrip("/")
    body = (
        f"This is a test message from the Stackweight server at {base}, sent with "
        f"stackweight-server mail test through the {mailer.provider} mail provider.\n"
    )
    try:
        asyncio.run(mailer.deliver(to, "Stackweight test message", body))
    except MailError as exc:
        typer.echo(f"The {mailer.provider} provider did not send the message: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"Sent a test message to {to} through {mailer.provider}.")


openapi_app = typer.Typer(help="The OpenAPI document.", no_args_is_help=True)
app.add_typer(openapi_app, name="openapi")


@openapi_app.command("export")
def openapi_export(
    out: Annotated[
        Path | None, typer.Option(help="Write to this file instead of standard output.")
    ] = None,
    check: Annotated[
        bool, typer.Option(help="Exit with 1 when --out differs from the current document.")
    ] = False,
) -> None:
    """Print or write the OpenAPI document of this server version."""
    from stackweight_server.openapi import render_openapi

    text = render_openapi()
    if out is None:
        if check:
            raise typer.BadParameter("--check needs --out.", param_hint="--check")
        typer.echo(text, nl=False)
        return
    if check:
        current = out.read_text(encoding="utf-8") if out.exists() else ""
        if current != text:
            typer.echo(f"{out} is out of date. Run: stackweight-server openapi export --out {out}")
            raise typer.Exit(code=1)
        typer.echo(f"{out} is current.")
        return
    out.write_text(text, encoding="utf-8")
    typer.echo(f"Wrote {out}.")


def main() -> None:
    """Run the command line."""
    app()

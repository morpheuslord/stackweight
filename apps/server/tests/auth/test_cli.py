import asyncio

from typer.testing import CliRunner

from stackweight_server.cli import app as cli_app
from stackweight_server.settings import Settings


def _env(settings: Settings) -> dict[str, str]:
    return {
        "DATABASE_URL": str(settings.database_url),
        "REDIS_URL": str(settings.redis_url),
        "SECRET_KEY_ENCRYPTION": settings.secret_key_encryption.get_secret_value(),
        "PUBLIC_BASE_URL": str(settings.public_base_url),
    }


def test_create_superadmin_cli(settings: Settings) -> None:
    runner = CliRunner()
    env = _env(settings)
    result = runner.invoke(
        cli_app,
        ["create-superadmin", "--email", "root@example.com"],
        input="a long admin password\na long admin password\n",
        env=env,
    )
    assert result.exit_code == 0, result.output
    assert "a long admin password" not in result.output
    again = runner.invoke(
        cli_app,
        ["create-superadmin", "--email", "ROOT@example.com"],
        input="a long admin password\na long admin password\n",
        env=env,
    )
    assert again.exit_code == 1
    short = runner.invoke(
        cli_app,
        ["create-superadmin", "--email", "x@example.com"],
        input="short\nshort\n",
        env=env,
    )
    assert short.exit_code == 2

    async def check() -> None:
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        from stackweight_server.auth.passwords import PasswordService
        from stackweight_server.repositories.users import UserRepository

        engine = create_async_engine(settings.database_url_async)
        async with async_sessionmaker(engine)() as db:
            user = await UserRepository(db).get_by_email("root@example.com")
            assert user is not None and user.is_superadmin
            assert PasswordService().verify(user.password_hash or "", "a long admin password")
        await engine.dispose()

    asyncio.run(check())


def test_migrate_cli(settings: Settings) -> None:
    result = CliRunner().invoke(cli_app, ["migrate"], env=_env(settings))
    assert result.exit_code == 0, result.output

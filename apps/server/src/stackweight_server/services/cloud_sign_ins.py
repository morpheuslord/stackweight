"""How a project signs in to its clouds, set by its maintainers and used by its scans."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final, Literal

import structlog
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from stackweight.security.sign_in import (
    AwsKey,
    AwsRole,
    AzureApp,
    AzureSecret,
    Cloud,
    GivenSignIn,
    GoogleIdentity,
    GoogleKey,
    SignInDetails,
)
from stackweight_server.auth.crypto import SecretBoxError
from stackweight_server.cloud_identity.issuer import CloudIdentity, subject_of
from stackweight_server.cloud_identity.kept import details_of, signed_in
from stackweight_server.cloud_identity.setup import audience_of, commands
from stackweight_server.db.models import CloudScan, CloudSignIn, Project
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.rbac.permissions import Permission
from stackweight_server.repositories.projects import ProjectRepository
from stackweight_server.services.cloud_scans import environment_of
from stackweight_server.services.context import ServiceContext

_log = structlog.get_logger(__name__)

CLOUDS: Final[tuple[Cloud, ...]] = ("aws", "azure", "gcp")
_ENVIRONMENT: Final = re.compile(r"[a-z0-9-]{0,80}")
"""An environment is part of what a cloud trusts, and Google takes 127 characters of that."""
_WITH_KEY: Final = (AwsKey, AzureSecret, GoogleKey)


class GoogleKeyFile(BaseModel):
    """The key file of a service account, as Google Cloud made it. It is the secret."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["google_key_file"] = "google_key_file"
    project_id: str | None = None
    """The project to read, when it is not the one that the service account belongs to."""


Entered = Annotated[
    AwsRole | AwsKey | AzureApp | AzureSecret | GoogleIdentity | GoogleKeyFile,
    Field(discriminator="kind"),
]
"""How somebody says that a cloud is signed in to."""


@dataclass(frozen=True, slots=True)
class SignIns:
    """The sign-ins of one environment, and what it takes to add one with OIDC."""

    environment: str
    rows: Sequence[CloudSignIn]
    issuer: str
    subject: str
    problem: str | None
    """Why the ways with OIDC can't work here; ``None`` when they can."""
    commands: dict[Cloud, str]


def _refuse(detail: str, code: str) -> UnprocessableProblem:
    return UnprocessableProblem(detail, extra={"code": code})


def _google_key(entered: GoogleKeyFile, secret: str) -> tuple[GoogleKey, str]:
    """Return what a key file says, and its private key, which is all that is secret in it.

    Raises:
        UnprocessableProblem: It is no key file of a service account.
    """
    try:
        file = json.loads(secret)
        if not isinstance(file, dict) or file.get("type") != "service_account":
            raise ValueError
        details = GoogleKey.model_validate(
            {
                "project_id": entered.project_id or file.get("project_id"),
                "service_account": file.get("client_email"),
                "key_id": file.get("private_key_id"),
            }
        )
        key = str(file.get("private_key"))
        if not isinstance(load_pem_private_key(key.encode(), None), RSAPrivateKey):
            raise ValueError
    except (ValueError, TypeError, ValidationError, UnsupportedAlgorithm):
        raise _refuse(
            "This is no key file of a service account. Google Cloud makes one under IAM, Service "
            "accounts, Keys, Create new key, JSON. Paste all of it.",
            "not_a_key_file",
        ) from None  # the reason may quote what was entered
    return details, key


class CloudSignInService:
    """What maintainers do with the sign-ins of a project.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx
        self.identity = CloudIdentity(ctx.db, ctx.services.secret_box, ctx.services.settings)

    async def _project(self, project_id: uuid.UUID) -> Project:
        """Return a project to somebody who may change it and signed in as a person."""
        await self.ctx.authorizer.require_project(
            self.ctx.principal, project_id, Permission.PROJECT_SETTINGS_UPDATE
        )
        self.ctx.require_user()
        project = await ProjectRepository(self.ctx.db).get(project_id)
        if project is None:  # pragma: no cover - deleted between the two reads
            raise NotFoundProblem("The project does not exist or you cannot see it.")
        return project

    @staticmethod
    def _environment(name: str | None) -> str:
        named = environment_of(name)
        if not _ENVIRONMENT.fullmatch(named):
            raise _refuse(
                "A sign-in takes an environment with at most 80 letters, digits and dashes.",
                "environment_not_usable",
            )
        return named

    async def show(self, project_id: uuid.UUID, environment: str | None) -> SignIns:
        """Return the sign-ins of an environment, without their secrets."""
        project = await self._project(project_id)
        named = self._environment(environment)
        if self.identity.problem is None:  # the commands below have a cloud look for its key
            await self.identity.ready()
            await self.ctx.commit()
        subject = subject_of(project.id, named)
        issuer = self.identity.issuer
        return SignIns(
            environment=named,
            rows=await signed_in(self.ctx.db, project.id, named),
            issuer=issuer,
            subject=subject,
            problem=self.identity.problem,
            commands={cloud: commands(cloud, issuer, subject) for cloud in CLOUDS},
        )

    async def save(
        self,
        project_id: uuid.UUID,
        environment: str | None,
        entered: Entered,
        secret: SecretStr | None,
    ) -> CloudSignIn:
        """Put a sign-in in place of the one that the environment has for this cloud.

        Raises:
            UnprocessableProblem: A key is missing or is none, or OIDC can't work here.
        """
        project = await self._project(project_id)
        named = self._environment(environment)
        given = secret.get_secret_value().strip() if secret is not None else ""
        details: SignInDetails
        if isinstance(entered, GoogleKeyFile):
            details, given = await asyncio.to_thread(_google_key, entered, given)
        else:
            details = entered
        kept = await signed_in(self.ctx.db, project.id, named)
        row = next((r for r in kept if r.cloud == details.cloud), None)
        sealed = self._sealed(details, given, row)
        if row is None:
            row = CloudSignIn(project_id=project.id, environment=named, cloud=details.cloud)
            self.ctx.db.add(row)
        row.details = details.model_dump(mode="json")
        row.secret_enc, row.updated_by, row.last_used_at = sealed, self.ctx.user_id, None
        await self.ctx.db.flush()
        await self._audit("cloud_sign_in.saved", project, row)
        if sealed is None:
            await self.identity.ready()
        await self.ctx.commit()
        await self.ctx.db.refresh(row)
        return row

    def _sealed(self, details: SignInDetails, given: str, row: CloudSignIn | None) -> bytes | None:
        """Return the sealed key, the one from before when nobody entered another."""
        if not isinstance(details, _WITH_KEY):
            if given:
                raise _refuse("This way to sign in has no key. Leave it out.", "no_key_wanted")
            if self.identity.problem is not None:
                raise _refuse(self.identity.problem, "issuer_not_public")
            return None
        if given:
            if not isinstance(details, GoogleKey) and re.search(r"\s", given):
                raise _refuse("A key has no spaces in it.", "not_a_key")
            return self.ctx.services.secret_box.seal(given.encode("utf-8"))
        if row is None or row.secret_enc is None or _who(details) != _who(details_of(row)):
            raise _refuse("Enter the key as well.", "key_required")
        return row.secret_enc

    async def remove(self, project_id: uuid.UUID, environment: str | None, cloud: Cloud) -> None:
        """Forget a sign-in. What the cloud itself trusts stays, for its owner to remove."""
        project = await self._project(project_id)
        for row in await signed_in(self.ctx.db, project.id, self._environment(environment)):
            if row.cloud == cloud:
                await self._audit("cloud_sign_in.removed", project, row)
                await self.ctx.db.delete(row)
        await self.ctx.commit()

    async def _audit(self, action: str, project: Project, row: CloudSignIn) -> None:
        data = {"cloud": row.cloud, "environment": row.environment, "kind": row.details["kind"]}
        await self.ctx.audit(action, "cloud_sign_in", row.id, org_id=project.org_id, data=data)

    async def hand_out(self, scan: CloudScan) -> list[GivenSignIn]:
        """Return the sign-ins for a scan to the scanner that runs it. This commits.

        Raises:
            ConflictProblem: One was removed meanwhile, or can't be opened any more.
        """
        rows = [
            row
            for row in await signed_in(self.ctx.db, scan.project_id, scan.environment)
            if row.cloud in scan.scope.get("clouds", ())
        ]
        if not rows:
            raise ConflictProblem(
                "The project has no sign-in for this scan any more.", extra={"code": "no_sign_in"}
            )
        subject = subject_of(scan.project_id, scan.environment)
        out = [await self._given(row, subject) for row in rows]
        project = await ProjectRepository(self.ctx.db).get(scan.project_id)
        now = datetime.now(UTC)
        for row in rows:
            first = row.last_used_at is None or row.last_used_at < (scan.started_at or now)
            if first and project is not None:  # and not each time that a token is renewed
                await self._audit("cloud_sign_in.used", project, row)
            row.last_used_at = now
        await self.ctx.commit()
        return out

    async def _given(self, row: CloudSignIn, subject: str) -> GivenSignIn:
        details = details_of(row)
        if not isinstance(details, _WITH_KEY):
            secret = await self.identity.token(subject, audience_of(details))
        else:
            try:
                secret = self.ctx.services.secret_box.open(row.secret_enc or b"").decode("utf-8")
            except SecretBoxError:
                _log.warning("cloud_sign_in_not_readable", sign_in_id=str(row.id))
                raise ConflictProblem(
                    "The server can't open the project's key any more, because "
                    "SECRET_KEY_ENCRYPTION is another one now. Enter the key again.",
                    extra={"code": "sign_in_not_readable"},
                ) from None
        return GivenSignIn(details=details, secret=SecretStr(secret))


def _who(details: SignInDetails) -> tuple[str, str]:
    """Return whose key it is, so that a key is never kept for somebody else."""
    if isinstance(details, AwsKey):
        return details.kind, details.access_key_id
    if isinstance(details, AzureApp):
        return details.kind, f"{details.tenant_id}/{details.client_id}"
    return details.kind, getattr(details, "key_id", "")

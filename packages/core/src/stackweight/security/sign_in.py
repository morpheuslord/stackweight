"""A sign-in to a cloud that comes from the server, for one scan.

A project can say in the web app how its cloud is signed in to. There are two ways for each
cloud. With OIDC, the cloud trusts tokens that the server signs, so nobody stores a key of the
cloud; the cloud's own library exchanges the token for a sign-in of an hour at most. The other
way is a key of the cloud, which the server keeps sealed.

The scanner gets either of them only for a scan that it runs, writes what the cloud's library
wants as a file to a folder of its own, and deletes that folder when the scan is over.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404  # runs cloudg's own Python with a fixed text, without a shell
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import TracebackType
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from stackweight.errors import StackweightError
from stackweight.hiding.values import hide_message

__all__ = [
    "AwsKey",
    "AwsRole",
    "AzureApp",
    "AzureSecret",
    "Cloud",
    "GivenSignIn",
    "GoogleIdentity",
    "GoogleKey",
    "SignInDetails",
    "SignInRefused",
    "SignedIn",
    "cloudg_python",
]

Cloud = Literal["aws", "azure", "gcp"]
_NAMES: Final = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
_OF: Final[Mapping[str, tuple[str, ...]]] = {
    "aws": ("AWS_",),
    "azure": ("AZURE_", "ARM_"),
    "gcp": ("GOOGLE_", "GCP_", "GCLOUD_", "CLOUDSDK_"),
}
"""How the settings of a cloud's library begin."""
_STAYS: Final = frozenset({"AWS_CA_BUNDLE"})
"""What is about the network and not about who one is."""

_Uuid = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"
    ),
]
_ProjectId = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[a-z][a-z0-9-]{4,61}[a-z0-9]$")
]
_Account = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        max_length=200,
        pattern=r"^[a-z0-9][a-z0-9-]*@[a-z0-9-]+(\.[a-z0-9-]+)*\.gserviceaccount\.com$",
    ),
]


class _Details(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AwsRole(_Details):
    """A role of AWS that trusts the server's tokens."""

    kind: Literal["aws_role"] = "aws_role"
    role_arn: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            max_length=640,
            pattern=r"^arn:aws(-cn|-us-gov)?:iam::[0-9]{12}:role/[A-Za-z0-9_+=,.@/-]+$",
        ),
    ]

    @property
    def cloud(self) -> Cloud:
        """The cloud it is for."""
        return "aws"

    @property
    def account(self) -> str:
        """The account that is read."""
        return f"aws:{self.role_arn.split(':')[4]}"


class AwsKey(_Details):
    """An access key of AWS. Its secret is kept apart."""

    kind: Literal["aws_key"] = "aws_key"
    access_key_id: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=128, pattern=r"^AKIA[A-Z0-9]{12,}$"),
    ]

    @property
    def cloud(self) -> Cloud:
        """The cloud it is for."""
        return "aws"

    @property
    def account(self) -> str:
        """The key stands for the account, which only AWS can name."""
        return f"aws:{self.access_key_id}"


class AzureApp(_Details):
    """An app registration of Azure with a federated credential for the server's tokens."""

    kind: Literal["azure_app"] = "azure_app"
    tenant_id: _Uuid
    client_id: _Uuid
    subscription_id: _Uuid

    @property
    def cloud(self) -> Cloud:
        """The cloud it is for."""
        return "azure"

    @property
    def account(self) -> str:
        """The subscription that is read."""
        return f"azure:{self.subscription_id}"


class AzureSecret(AzureApp):
    """An app registration of Azure with a client secret, which is kept apart."""

    kind: Literal["azure_secret"] = "azure_secret"  # type: ignore[assignment]


class GoogleIdentity(_Details):
    """A service account of Google Cloud that a workload identity pool lets the server act as."""

    kind: Literal["google_identity"] = "google_identity"
    project_id: _ProjectId
    provider: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            pattern=r"^projects/[0-9]{1,20}/locations/global/workloadIdentityPools/[a-z0-9-]{4,32}"
            r"/providers/[a-z0-9-]{4,32}$",
        ),
    ]
    service_account: _Account

    @property
    def cloud(self) -> Cloud:
        """The cloud it is for."""
        return "gcp"

    @property
    def account(self) -> str:
        """The project that is read."""
        return f"gcp:{self.project_id}"


class GoogleKey(_Details):
    """A key of a service account of Google Cloud. The private key is kept apart."""

    kind: Literal["google_key"] = "google_key"
    project_id: _ProjectId
    service_account: _Account
    key_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8,64}$")]

    @property
    def cloud(self) -> Cloud:
        """The cloud it is for."""
        return "gcp"

    @property
    def account(self) -> str:
        """The project that is read."""
        return f"gcp:{self.project_id}"


SignInDetails = Annotated[
    AwsRole | AwsKey | AzureApp | AzureSecret | GoogleIdentity | GoogleKey,
    Field(discriminator="kind"),
]
"""How to sign in to a cloud, without what is secret about it."""


class GivenSignIn(BaseModel):
    """What the server hands to a scanner for one scan.

    ``secret`` is the server's token for the ways with OIDC, and otherwise the key.
    """

    model_config = ConfigDict(extra="ignore", frozen=True)

    details: SignInDetails
    secret: SecretStr


class SignInRefused(StackweightError):
    """A cloud did not accept a sign-in."""


_ASK: Final[Mapping[str, str]] = {
    "aws": (
        "import boto3; from botocore.config import Config; "
        "c = Config(connect_timeout=10, read_timeout=10, retries={'max_attempts': 2}); "
        "boto3.client('sts', config=c).get_caller_identity()"
    ),
    "azure": (
        "import os; from azure import identity as i; e = os.environ; "
        "t, c = e['AZURE_TENANT_ID'], e['AZURE_CLIENT_ID']; "
        "f = e.get('AZURE_FEDERATED_TOKEN_FILE'); "
        "x = i.WorkloadIdentityCredential(tenant_id=t, client_id=c, token_file_path=f) if f else "
        "i.ClientSecretCredential(t, c, e['AZURE_CLIENT_SECRET']); "
        "x.get_token('https://management.azure.com/.default')"
    ),
    "gcp": (
        "import google.auth; from google.auth.transport.requests import Request; "
        "c, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform']); "
        "c.refresh(Request())"
    ),
}
"""The smallest question to each cloud that only somebody who is signed in gets an answer to."""


def cloudg_python() -> Path | None:
    """Return the Python that cloudg starts with, which has the libraries of the clouds."""
    program = shutil.which("cloudg")
    if program is None:
        return None
    try:
        with Path(program).open("rb") as handle:
            first = handle.readline(500)
        python = Path(os.fsdecode(first[2:].strip()))
        return python if first.startswith(b"#!") and python.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


class SignedIn:
    """The sign-ins of one scan, as files and settings for the clouds' own libraries.

    Use it as a context: the files are gone at its end. ``environment`` is what the programs that
    read the cloud get. For a cloud with a sign-in from the server it has nothing of the
    scanner's own, so that one never stands in for the other.
    """

    def __init__(
        self, given: Sequence[GivenSignIn], *, keep_own: bool, regions: Sequence[str] = ()
    ) -> None:
        """Write the files.

        Args:
            given: One sign-in for each cloud.
            keep_own: Whether a cloud without one may be read with the scanner's own sign-in.
            regions: The regions of the scan. AWS wants one to ask for the sign-in.
        """
        # Closed by close(), which the context calls.
        self._held = tempfile.TemporaryDirectory(  # pylint: disable=consider-using-with
            prefix="stackweight-sign-in-"
        )
        self._folder = Path(self._held.name)
        self.clouds: tuple[Cloud, ...] = tuple(g.details.cloud for g in given)
        without = [c for c in _OF if c in self.clouds or not keep_own]
        begin = tuple(p for c in without for p in _OF[c])
        self.environment = {
            k: v for k, v in os.environ.items() if k in _STAYS or not k.startswith(begin)
        }
        if "aws" in without:
            named = next((r for r in regions if r[-1:].isdigit()), "us-east-1")
            self.environment |= {
                "AWS_CONFIG_FILE": os.devnull,
                "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
                "AWS_EC2_METADATA_DISABLED": "true",
                "AWS_DEFAULT_REGION": named,
                "AWS_STS_REGIONAL_ENDPOINTS": "regional",
            }
        for one in given:
            self.environment |= self._settings(one)

    def __enter__(self) -> Self:
        """Return itself."""
        return self

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """Delete the files."""
        self.close()

    def close(self) -> None:
        """Delete the files."""
        self._held.cleanup()

    @property
    def expires(self) -> bool:
        """Whether there is a token in it, which has to be renewed while the scan goes on."""
        return any(p.suffix == ".jwt" for p in self._folder.iterdir())

    def renew(self, given: Sequence[GivenSignIn]) -> None:
        """Put newer tokens in place. The libraries read the files again when they need to."""
        for one in given:
            if one.details.cloud in self.clouds and one.details.kind in _TOKENS:
                self._token(one)

    def check(self) -> None:
        """Ask every cloud whether it accepts its sign-in, before anything else is read.

        Raises:
            SignInRefused: One does not, with what it said.
        """
        python = cloudg_python()
        if python is None:  # without the libraries, the scan itself finds out
            return
        for cloud in self.clouds:
            try:
                # The Python that cloudg itself starts with, and a fixed text.
                done = subprocess.run(  # noqa: S603  # nosec B603
                    [str(python), "-I", "-c", _ASK[cloud]],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=120,
                    check=False,
                    env=self.environment,
                )
            except (OSError, subprocess.TimeoutExpired):
                msg = f"{_NAMES[cloud]} did not answer when the scanner signed in."
                raise SignInRefused(msg) from None
            if done.returncode:
                lines = [line for line in done.stderr.splitlines() if line.strip()]
                if lines and lines[-1].startswith("ModuleNotFoundError"):
                    continue  # cloudg says better what it needs for this cloud
                why = hide_message(_reason(lines))[:600]
                msg = f"{_NAMES[cloud]} did not accept the sign-in of this project: {why}"
                raise SignInRefused(msg)

    # -- each cloud --------------------------------------------------------------------------------

    def _settings(self, one: GivenSignIn) -> dict[str, str]:
        what, secret = one.details, one.secret.get_secret_value()
        if isinstance(what, AwsRole):
            return {
                "AWS_ROLE_ARN": what.role_arn,
                "AWS_ROLE_SESSION_NAME": "stackweight-scanner",
                "AWS_WEB_IDENTITY_TOKEN_FILE": self._token(one),
            }
        if isinstance(what, AwsKey):
            return {"AWS_ACCESS_KEY_ID": what.access_key_id, "AWS_SECRET_ACCESS_KEY": secret}
        if isinstance(what, AzureApp):
            held = (
                {"AZURE_CLIENT_SECRET": secret}
                if isinstance(what, AzureSecret)
                else {"AZURE_FEDERATED_TOKEN_FILE": self._token(one)}
            )
            return {
                "AZURE_TENANT_ID": what.tenant_id,
                "AZURE_CLIENT_ID": what.client_id,
                "AZURE_SUBSCRIPTION_ID": what.subscription_id,
                **held,
            }
        document = (
            _google_key(what, secret)
            if isinstance(what, GoogleKey)
            else _google_identity(what, self._token(one))
        )
        return {
            "GOOGLE_APPLICATION_CREDENTIALS": self._write("google.json", json.dumps(document)),
            "GOOGLE_CLOUD_PROJECT": what.project_id,
        }

    def _token(self, one: GivenSignIn) -> str:
        return self._write(f"{one.details.cloud}.jwt", one.secret.get_secret_value())

    def _write(self, name: str, text: str) -> str:
        """Write a file that only this user can read, whole or not at all."""
        path, new = self._folder / name, self._folder / f"{name}.new"
        new.unlink(missing_ok=True)
        handle = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        new.replace(path)
        return str(path)


_GOOGLE_KEY_FILE: Final = "service_account"
"""What a key file calls itself. Next to its name, scanners for secrets take it for a key."""
_TOKENS: Final = frozenset({"aws_role", "azure_app", "google_identity"})


def _google_identity(what: GoogleIdentity, token: str) -> dict[str, Any]:
    """Return what Google's libraries call an external account."""
    return {
        "type": "external_account",
        "audience": f"//iam.googleapis.com/{what.provider}",
        "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",  # nosec B105  # a type
        "token_url": "https://sts.googleapis.com/v1/token",  # nosec B105  # an address
        "service_account_impersonation_url": "https://iamcredentials.googleapis.com/v1/projects/-/"
        f"serviceAccounts/{what.service_account}:generateAccessToken",
        "credential_source": {"file": token},
    }


def _google_key(what: GoogleKey, private_key: str) -> dict[str, Any]:
    """Return a key file with Google's own address, whatever the file said that was entered."""
    return {
        "type": _GOOGLE_KEY_FILE,
        "project_id": what.project_id,
        "private_key_id": what.key_id,
        "private_key": private_key,
        "client_email": what.service_account,
        "token_uri": "https://oauth2.googleapis.com/token",  # nosec B105  # an address
    }


def _reason(lines: Sequence[str]) -> str:
    """Return what an exception said: from its name on, without where it was raised."""
    for at in range(len(lines) - 1, -1, -1):
        name, _, _said = lines[at].partition(":")
        if "." in name and " " not in name and name.replace(".", "").replace("_", "").isalnum():
            return " ".join(line.strip() for line in lines[at : at + 4]).partition(": ")[2]
    return lines[-1].strip() if lines else "it gave no reason"

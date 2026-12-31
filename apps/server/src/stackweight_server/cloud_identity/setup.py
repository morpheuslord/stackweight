"""What somebody runs once in their own cloud, so that it trusts one project of this server.

Each text can be pasted into the cloud's own shell as it is. It makes something that may only
read, and lets in nobody but the project and environment that it names.
"""

from __future__ import annotations

import hashlib
import json
from typing import Final

from stackweight.security.sign_in import Cloud, GoogleIdentity, SignInDetails

_AWS_AUDIENCE: Final = "sts.amazonaws.com"
_AZURE_AUDIENCE: Final = "api://AzureADTokenExchange"


def name_of(subject: str) -> str:
    """Return what the role, app or service account is called: one for each project's environment.

    Google Cloud takes at most 30 characters.
    """
    return f"stackweight-{hashlib.sha256(subject.encode()).hexdigest()[:8]}"


def audience_of(details: SignInDetails) -> str:
    """Return for whom a token is made: the part of the cloud that takes it."""
    if isinstance(details, GoogleIdentity):
        return f"https://iam.googleapis.com/{details.provider}"
    return _AWS_AUDIENCE if details.cloud == "aws" else _AZURE_AUDIENCE


def _aws(issuer: str, subject: str) -> str:
    name, where = name_of(subject), issuer.removeprefix("https://")
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Federated": f"arn:aws:iam::ACCOUNT:oidc-provider/{where}"},
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringEquals": {f"{where}:aud": _AWS_AUDIENCE, f"{where}:sub": subject}
                },
            }
        ],
    }
    policy = "arn:aws:iam::aws:policy"
    return f"""\
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
# Once for each account. It says EntityAlreadyExists when another project did it before.
aws iam create-open-id-connect-provider --url {issuer} --client-id-list {_AWS_AUDIENCE}
cat > stackweight-trust.json <<END
{json.dumps(trust, indent=2).replace("::ACCOUNT:", "::$ACCOUNT:")}
END
aws iam create-role --role-name {name} --assume-role-policy-document file://stackweight-trust.json
aws iam attach-role-policy --role-name {name} --policy-arn {policy}/SecurityAudit
aws iam attach-role-policy --role-name {name} --policy-arn {policy}/job-function/ViewOnlyAccess
echo "Role: arn:aws:iam::$ACCOUNT:role/{name}"
"""


def _azure(issuer: str, subject: str) -> str:
    name = name_of(subject)
    trust = {
        "name": name,
        "issuer": issuer,
        "subject": subject,
        "audiences": [_AZURE_AUDIENCE],
    }
    return f"""\
SUBSCRIPTION=$(az account show --query id --output tsv)
APP=$(az ad app create --display-name {name} --query appId --output tsv)
az ad sp create --id "$APP"
az role assignment create --assignee "$APP" --role Reader --scope "/subscriptions/$SUBSCRIPTION"
az ad app federated-credential create --id "$APP" --parameters '{json.dumps(trust)}'
echo "Tenant: $(az account show --query tenantId --output tsv)"
echo "Client: $APP"
echo "Subscription: $SUBSCRIPTION"
"""


def _google(issuer: str, subject: str) -> str:
    pool = "projects/$NUMBER/locations/global/workloadIdentityPools/stackweight"
    name = name_of(subject)
    account = f"{name}@$PROJECT.iam.gserviceaccount.com"
    add = 'gcloud projects add-iam-policy-binding "$PROJECT" --condition=None'
    return f"""\
PROJECT=$(gcloud config get-value project)
NUMBER=$(gcloud projects describe "$PROJECT" --format="value(projectNumber)")
gcloud services enable iam.googleapis.com sts.googleapis.com iamcredentials.googleapis.com
# Once for each Google Cloud project. It says ALREADY_EXISTS when that was done before.
gcloud iam workload-identity-pools create stackweight --location=global
gcloud iam workload-identity-pools providers create-oidc stackweight --location=global \\
  --workload-identity-pool=stackweight --issuer-uri={issuer} \\
  --attribute-mapping=google.subject=assertion.sub
gcloud iam service-accounts create {name}
{add} --role=roles/viewer --member="serviceAccount:{account}"
{add} --role=roles/iam.securityReviewer --member="serviceAccount:{account}"
gcloud iam service-accounts add-iam-policy-binding "{account}" \\
  --role=roles/iam.workloadIdentityUser \\
  --member="principal://iam.googleapis.com/{pool}/subject/{subject}"
echo "Project: $PROJECT"
echo "Provider: {pool}/providers/stackweight"
echo "Service account: {account}"
"""


def commands(cloud: Cloud, issuer: str, subject: str) -> str:
    """Return the commands for a cloud's own shell."""
    return {"aws": _aws, "azure": _azure, "gcp": _google}[cloud](issuer, subject)

# syntax=docker/dockerfile:1
#
# Stackweight's cloud scanner: cloudg's own image, with Prowler, Checkov and Trivy in it, and a
# small program that asks a Stackweight server for work. Optional: only the compose profile
# security-scan starts it. It is never part of the server image, which reads no cloud.
# Build from the repository root:
#   docker build -f docker/scanner.Dockerfile -t stackweight-scanner .
#
# Both images are pinned by digest. The Python of the first stage has to be the one that cloudg's
# image is made from, 3.12, because the program is copied over with its libraries.

FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build

COPY --from=astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/stackweight

WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/README.md packages/core/LICENSE packages/core/THIRD_PARTY_NOTICES.md packages/core/
COPY apps/server/pyproject.toml apps/server/
COPY packages/core/src packages/core/src
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --frozen --no-dev --no-editable --package stackweight

# GVA, which reads logs. It has an environment of its own, so that neither changes the packages of
# the other, with the versions of its own lock file. No release has the log reading yet, so it is
# pinned to a commit.
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS gva

COPY --from=astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/opt/gva

ADD https://github.com/morpheuslord/GPT_Vuln-analyzer.git#8723dc04efed23c77845e006807de742817f1935 /src
WORKDIR /src
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --frozen --no-dev --no-editable --extra aws

FROM ghcr.io/morpheuslord/cloudg:1.0.2@sha256:6d08613292d33723bf3044e443c57983ff3a591141f41ee5f74bef223648fa7e

LABEL org.opencontainers.image.title="stackweight-scanner" \
      org.opencontainers.image.description="Reads a running cloud for Stackweight's security map, with cloudg" \
      org.opencontainers.image.source="https://github.com/morpheuslord/stackweight" \
      org.opencontainers.image.licenses="Apache-2.0"

COPY --from=build /opt/stackweight /opt/stackweight
COPY --from=gva /opt/gva /opt/gva

# The folder /sign-in holds what belongs to you: the sign-in to the cloud, and the keys of your
# projects. Environment variables work as well. See docs/deploy/security-scan.md.
ENV PYTHONUNBUFFERED=1 \
    AWS_SHARED_CREDENTIALS_FILE=/sign-in/aws-credentials \
    AWS_CONFIG_FILE=/sign-in/aws-config \
    GOOGLE_APPLICATION_CREDENTIALS=/sign-in/google.json \
    STACKWEIGHT_SCANNER_KEYS_FILE=/sign-in/keys \
    STACKWEIGHT_GVA_PYTHON=/opt/gva/bin/python \
    HOME=/cache

# The one folder that is kept and written to: the lists of known holes that Trivy downloads. All
# the rest of the image can be read-only.
USER root
RUN install --directory --owner cloudg --mode 700 /cache
USER cloudg
VOLUME ["/cache"]
WORKDIR /tmp

# It touches the file every few seconds, also in the middle of a scan.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["sh", "-c", "find /tmp/stackweight-alive -mmin -4 | grep -q ."]

ENTRYPOINT ["/opt/stackweight/bin/stackweight", "agent", "scanner", "--alive", "/tmp/stackweight-alive"]
CMD []

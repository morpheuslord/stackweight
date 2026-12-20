# syntax=docker/dockerfile:1
#
# Stackweight server image: the HTTP API and the background worker, one image, two commands.
# Build from the repository root:
#   docker build -f docker/server.Dockerfile -t stackweight-server .
#
# Base images are pinned by digest. Dependabot proposes updates.
#
# Behind a TLS-intercepting proxy, pass its CA certificate as a build secret. It is used for
# the download steps only and is not stored in the image:
#   docker build --secret id=build_ca,src=/path/to/ca.pem -f docker/server.Dockerfile .

# ---------------------------------------------------------------------------------------------
# Build stage: resolve the locked dependencies and install both workspace packages into a
# virtual environment under /opt/venv. Nothing from this stage but that directory is kept.
# ---------------------------------------------------------------------------------------------
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS build

COPY --from=astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /src

# Dependencies first, so source changes do not invalidate this layer.
COPY pyproject.toml uv.lock ./
COPY packages/core/pyproject.toml packages/core/README.md packages/core/LICENSE packages/core/THIRD_PARTY_NOTICES.md packages/core/
COPY apps/server/pyproject.toml apps/server/
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --frozen --no-dev --no-editable --package stackweight-server --no-install-workspace

# Then the two workspace packages, installed as regular (non-editable) wheels.
COPY packages/core/src packages/core/src
COPY apps/server/src apps/server/src
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi \
    && uv sync --frozen --no-dev --no-editable --package stackweight-server

# ---------------------------------------------------------------------------------------------
# Runtime stage: the Python interpreter, the virtual environment and two small scripts.
# No compilers, no package manager, no source tree. Runs as user 10001.
# ---------------------------------------------------------------------------------------------
FROM python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534 AS runtime

LABEL org.opencontainers.image.title="stackweight-server" \
      org.opencontainers.image.description="Stackweight server: HTTP API and background worker" \
      org.opencontainers.image.source="https://github.com/morpheuslord/stackweight" \
      org.opencontainers.image.licenses="Apache-2.0"

# The application needs neither pip nor a home directory.
RUN python -m pip uninstall --yes --quiet pip \
    && groupadd --system --gid 10001 stackweight \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
       --shell /usr/sbin/nologin stackweight \
    && mkdir -p /data/uploads \
    && install -d -m 0755 /usr/local/lib/stackweight \
    && chown 10001:10001 /data/uploads

COPY --from=build /opt/venv /opt/venv
COPY --chmod=0755 docker/server-entrypoint.sh /usr/local/bin/stackweight-entrypoint
COPY --chmod=0644 docker/healthcheck.py /usr/local/lib/stackweight/healthcheck.py

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UPLOAD_DIR=/data/uploads

USER 10001:10001
WORKDIR /data
VOLUME ["/data/uploads"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-I", "/usr/local/lib/stackweight/healthcheck.py"]

ENTRYPOINT ["stackweight-entrypoint"]
CMD ["api"]

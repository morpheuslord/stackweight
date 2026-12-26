#!/bin/sh
# End-to-end test of the compose deployment with locally built images.
#
#   tools/ci/compose-e2e.sh [server-image] [web-image]
#
# Defaults: stackweight-server:e2e and stackweight-web:e2e (both must share a tag). The
# script starts every service (PostgreSQL, Redis, the API, the worker, the pricing worker,
# the scheduler, the web app and Caddy) under the project name stackweight-e2e, creates three
# instance administrators with the CLI (one each for the agent smoke, the Playwright smoke
# test, which needs an administrator with no organisation yet, and the RBAC setup), and then
# runs:
#
#   1. the agent smoke: an agent key made through the API, `stackweight agent scan` of the
#      Terraform fixture stack against the API, and a wait until that scan is done;
#   2. Playwright (Chromium) from apps/web against Caddy: tests/e2e/stack-smoke.spec.ts
#      (sign in, organisation, project, upload, workspace), tests/e2e/rbac.spec.ts and
#      tests/e2e/history-live.spec.ts (history, compare, branches, deployments, load and
#      terminal sign-in, on a project of four deployments with made-up prices).
#
# Then it removes the stack and its volumes.
#
# Settings (environment variables):
#   E2E_SKIP_PLAYWRIGHT=1   skip step 2, for machines without a Playwright browser
#   E2E_PLAYWRIGHT_ARGS     extra arguments for `playwright test`, such as `--grep @api`
#   E2E_PLAYWRIGHT_IMAGE    run Playwright inside this container image (for example
#                           mcr.microsoft.com/playwright:v1.66.0-noble, matching the
#                           playwright-core pin) instead of on the host, for machines where
#                           no browser can be installed; it uses the host network and the
#                           checkout mounted at the same path
#   E2E_KEEP=1              leave the stack running afterwards (remove it with
#                           `docker compose --project-name stackweight-e2e down --volumes`)
#
# Needs docker with compose, curl, uv (for the agent) and, unless skipped, pnpm with the web
# app's dependencies installed and Chromium installed through Playwright.
set -eu

server_image="${1:-stackweight-server:e2e}"
web_image="${2:-stackweight-web:e2e}"

root="$(cd "$(dirname "$0")/../.." && pwd)"
compose_dir="$root/deploy/compose"
fixture="$root/packages/core/tests/fixtures/stacks/terraform/aws_dating_app"
env_file="$(mktemp)"
jar="$(mktemp)"
work="$(mktemp -d)"
project=stackweight-e2e
https_port=19443
server_port=19000
base="https://localhost:${https_port}"
api="${base}/api/v1"
admin_email=e2e-admin@example.com
rbac_email=e2e-rbac@example.com
agent_email=e2e-agent@example.com
password="e2e-$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24)"

if [ "${server_image##*:}" != "${web_image##*:}" ]; then
  echo "server and web images must share a tag" >&2
  exit 2
fi

cat >"$env_file" <<EOF
PUBLIC_BASE_URL=${base}
BIND_ADDRESS=127.0.0.1
WEB_PORT=19300
SERVER_PORT=${server_port}
SITE_ADDRESS=localhost
HTTP_PORT=19080
HTTPS_PORT=${https_port}
STACKWEIGHT_SERVER_IMAGE=${server_image%:*}
STACKWEIGHT_WEB_IMAGE=${web_image%:*}
STACKWEIGHT_VERSION=${server_image##*:}
EOF

compose() {
  docker compose --file "$compose_dir/compose.yaml" --project-name "$project" \
    --env-file "$env_file" --profile tls "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    compose ps -a || true
    compose logs --no-color --tail=150 || true
  fi
  if [ "${E2E_KEEP:-0}" = 1 ]; then
    echo "stack left running at ${base} (E2E_KEEP=1)"
  else
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  fi
  rm -rf "$env_file" "$jar" "$work"
  exit "$status"
}
trap cleanup EXIT INT TERM

# Calls the API through Caddy with the agent smoke administrator's session. Unsafe methods
# carry the CSRF token from the session's cookie, as the web app does.
call() {
  method="$1"
  path="$2"
  shift 2
  csrf="$(awk '$6 == "sw_csrf" { print $7 }' "$jar")"
  curl --fail-with-body --silent --show-error --insecure --cookie "$jar" --cookie-jar "$jar" \
    --request "$method" --header "X-CSRF-Token: ${csrf}" "$@" "${api}${path}"
}

# Prints one top-level string field of a JSON document read from stdin.
field() {
  python3 -c 'import json, sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"
}

"$compose_dir/generate-secrets.sh" >/dev/null
compose config --quiet

echo "starting: postgres redis server"
# A registry that is slow to answer is asked again; what is still missing fails below.
for _ in 1 2 3; do
  compose pull --quiet postgres redis caddy && break
  sleep 20
done
compose up --detach --no-build --wait --wait-timeout 300 postgres redis server

# The history tests need prices that are the same in every run. The scheduler asks the price
# workers only for providers that have none, so these are in place before it starts.
echo "import the made-up prices of the photo shop"
rows="$root/packages/core/tests/fixtures/pricing/snapshots"
for cloud in aws azure; do
  uv run --project "$root" --package stackweight --frozen stackweight prices import \
    "$rows/photo_shop_${cloud}.rows.jsonl" --out "$work/${cloud}.jsonl.gz" \
    --source "fixture: made-up prices for tests"
  compose exec -T server sh -c \
    'cat >/tmp/prices.jsonl.gz && stackweight-server pricing import --force /tmp/prices.jsonl.gz' \
    <"$work/${cloud}.jsonl.gz"
done

services="worker pricing-worker scheduler web caddy"
echo "starting: $services"
# shellcheck disable=SC2086 # the service list is split on purpose
compose up --detach --no-build --wait --wait-timeout 300 $services

echo "readiness"
curl --fail --silent --show-error "http://127.0.0.1:${server_port}/readyz"
echo

echo "create three instance administrators"
for email in "$agent_email" "$admin_email" "$rbac_email"; do
  printf '%s\n%s\n' "$password" "$password" \
    | compose exec -T server stackweight-server create-superadmin --email "$email" 2>/dev/null
done

echo "agent smoke: sign in, create an organisation, a project and an agent key"
curl --fail-with-body --silent --show-error --insecure --cookie-jar "$jar" --output /dev/null \
  --header 'content-type: application/json' \
  --data "{\"email\":\"${agent_email}\",\"password\":\"${password}\"}" \
  "${api}/auth/login"
org_id="$(call POST /orgs --header 'content-type: application/json' \
  --data '{"name":"Agent smoke","slug":"agent-smoke"}' | field id)"
project_id="$(call POST "/orgs/${org_id}/projects" --header 'content-type: application/json' \
  --data '{"name":"Agent smoke","slug":"agent-smoke"}' | field id)"
token="$(call POST "/projects/${project_id}/agent-keys" --header 'content-type: application/json' \
  --data '{"name":"e2e agent","expires_in_days":1}' | field token)"

echo "agent smoke: stackweight agent scan"
# The agent talks to the API port directly over loopback HTTP, which --allow-http permits
# only for localhost; the key comes from the environment, never from the command line.
STACKWEIGHT_AGENT_KEY="$token" STACKWEIGHT_AGENT_CONFIG="$work/agent.toml" \
  uv run --project "$root" --package stackweight --frozen stackweight agent scan "$fixture" \
  --project "$project_id" --url "http://127.0.0.1:${server_port}" --allow-http \
  | tee "$work/agent.out"
scan_id="$(awk '$1 == "scan" { print $2 }' "$work/agent.out")"
if [ -z "$scan_id" ]; then
  echo "the agent printed no scan id" >&2
  exit 1
fi

echo "agent smoke: wait for scan ${scan_id}"
status=queued
for _ in $(seq 1 90); do
  status="$(call GET "/scans/${scan_id}" | field status)"
  case "$status" in
    "done" | "failed") break ;;
  esac
  sleep 2
done
echo "scan ${scan_id}: ${status}"
if [ "$status" != "done" ]; then
  call GET "/scans/${scan_id}" >&2 || true
  exit 1
fi
call GET "/scans/${scan_id}/graph" | python3 -c '
import json, sys
graph = json.load(sys.stdin)
count = len(graph["resources"])
print(f"graph has {count} resources")
sys.exit(0 if count > 5 else 1)
'

if [ "${E2E_SKIP_PLAYWRIGHT:-0}" = 1 ]; then
  echo "Playwright skipped (E2E_SKIP_PLAYWRIGHT=1)"
else
  echo "Playwright against ${base}"
  if [ -n "${E2E_PLAYWRIGHT_IMAGE:-}" ]; then
    # shellcheck disable=SC2086 # extra arguments are split on purpose
    docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" \
      --env HOME=/tmp --env CI="${CI:-}" --env STACKWEIGHT_E2E_BASE_URL="$base" \
      --env STACKWEIGHT_E2E_EMAIL="$admin_email" --env STACKWEIGHT_E2E_RBAC_EMAIL="$rbac_email" \
      --env STACKWEIGHT_E2E_PASSWORD="$password" \
      --volume "$root:$root" --workdir "$root/apps/web" "$E2E_PLAYWRIGHT_IMAGE" \
      node node_modules/@playwright/test/cli.js test --project=stack ${E2E_PLAYWRIGHT_ARGS:-}
  else
    # shellcheck disable=SC2086 # extra arguments are split on purpose
    (cd "$root/apps/web" && STACKWEIGHT_E2E_BASE_URL="$base" \
      STACKWEIGHT_E2E_EMAIL="$admin_email" STACKWEIGHT_E2E_RBAC_EMAIL="$rbac_email" \
      STACKWEIGHT_E2E_PASSWORD="$password" \
      pnpm exec playwright test --project=stack ${E2E_PLAYWRIGHT_ARGS:-})
  fi
fi

echo "compose end-to-end test passed"

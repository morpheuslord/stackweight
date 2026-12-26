#!/bin/sh
# Smoke test of the compose deployment with locally built images.
#
#   tools/ci/compose-smoke.sh [server-image] [web-image]
#
# Defaults: stackweight-server:smoke and stackweight-web:smoke. The script starts PostgreSQL,
# Redis, the API, the web app and Caddy under the project name stackweight-smoke, checks
# readiness, creates an administrator with the CLI, signs in through Caddy, and removes the
# stack and its volumes again. Secrets come from deploy/compose/generate-secrets.sh (existing
# files are kept). SMOKE_SERVICES lists the services to start; by default the worker, the
# pricing worker and the scheduler are included when the server image contains the job
# module, and the script then checks that each of them is healthy.
set -eu

server_image="${1:-stackweight-server:smoke}"
web_image="${2:-stackweight-web:smoke}"
services="${SMOKE_SERVICES:-}"

root="$(cd "$(dirname "$0")/../.." && pwd)"
compose_dir="$root/deploy/compose"
env_file="$(mktemp)"
jar="$(mktemp)"
project=stackweight-smoke
https_port=18443
server_port=18000
admin_email=admin@example.com
admin_password="smoke-$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24)"

cat >"$env_file" <<EOF
PUBLIC_BASE_URL=https://localhost:${https_port}
BIND_ADDRESS=127.0.0.1
WEB_PORT=13000
SERVER_PORT=${server_port}
SITE_ADDRESS=localhost
HTTP_PORT=18080
HTTPS_PORT=${https_port}
STACKWEIGHT_SERVER_IMAGE=${server_image%:*}
STACKWEIGHT_WEB_IMAGE=${web_image%:*}
STACKWEIGHT_VERSION=${server_image##*:}
EOF
if [ "${server_image##*:}" != "${web_image##*:}" ]; then
  echo "server and web images must share a tag" >&2
  exit 2
fi

compose() {
  docker compose --file "$compose_dir/compose.yaml" --project-name "$project" \
    --env-file "$env_file" --profile tls "$@"
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    compose ps -a || true
    compose logs --no-color --tail=100 || true
  fi
  compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  rm -f "$env_file" "$jar"
  exit "$status"
}
trap cleanup EXIT INT TERM

if [ -z "$services" ]; then
  services="postgres redis server web caddy"
  if docker run --rm --entrypoint python "$server_image" -c \
    'import importlib.util, sys; sys.exit(importlib.util.find_spec("stackweight_server.jobs") is None)'; then
    services="$services worker pricing-worker scheduler"
  fi
fi

# Prints the health status of one service's container ("healthy", "starting" ...).
health() {
  docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
    "$(compose ps --quiet "$1")"
}

"$compose_dir/generate-secrets.sh" >/dev/null
compose config --quiet

echo "starting: $services"
# A registry that is slow to answer is asked again; what is still missing fails below.
for _ in 1 2 3; do
  compose pull --quiet postgres redis caddy && break
  sleep 20
done
# shellcheck disable=SC2086 # the service list is split on purpose
compose up --detach --no-build --wait --wait-timeout 240 $services

for service in worker pricing-worker scheduler; do
  case " $services " in
    *" $service "*)
      status="$(health "$service")"
      echo "$service: $status"
      if [ "$status" != healthy ]; then
        echo "$service is not healthy" >&2
        exit 1
      fi
      ;;
  esac
done

case " $services " in
  *" pricing-worker "*)
    echo "pricing worker serves the pricing queue"
    compose exec -T pricing-worker cat /proc/1/cmdline | tr '\0' ' ' | grep -q -- '--queues pricing'
    ;;
esac

echo "readiness"
curl --fail --silent --show-error "http://127.0.0.1:${server_port}/readyz"
echo

echo "web app through Caddy"
curl --fail --silent --show-error --insecure --output /dev/null \
  "https://localhost:${https_port}/sign-in"

echo "create the first administrator"
printf '%s\n%s\n' "$admin_password" "$admin_password" \
  | compose exec -T server stackweight-server create-superadmin --email "$admin_email" 2>/dev/null

echo "sign in through Caddy"
curl --fail --silent --show-error --insecure --cookie-jar "$jar" --output /dev/null \
  --header 'content-type: application/json' \
  --data "{\"email\":\"${admin_email}\",\"password\":\"${admin_password}\"}" \
  "https://localhost:${https_port}/api/v1/auth/login"
curl --fail --silent --show-error --insecure --cookie "$jar" \
  "https://localhost:${https_port}/api/v1/auth/me" | grep -q '"is_superadmin":true'

echo "compose smoke test passed"

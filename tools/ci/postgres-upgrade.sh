#!/bin/sh
# Upgrades a real Stackweight 1.0.1, with its PostgreSQL 16 data, to this version and PostgreSQL 19.
#
#   tools/ci/postgres-upgrade.sh [server-image] [setup...]
#
# Defaults: stackweight-server:smoke, and both setups: compose (deploy/compose, named volumes) and
# komodo (deploy/komodo, host folders). For each setup it starts the released 1.0.1 from the files of
# its tag, makes an administrator, a project and a scan, and then checks that
#
#   1. the new version does not start on the old data, and says what to do;
#   2. with the profile postgres-upgrade it does, with the same administrator, project and scan;
#   3. the backup can be read, and not one byte of the old data changed;
#   4. going back to 1.0.1 works, on the old data;
#   5. after that, the new version refuses to go on as if nothing happened.
#
# OLD_SERVER_IMAGE names another 1.0.1 image, for machines that cannot pull the released one.
# Needs docker with compose, and git with the tag v1.0.1.
set -eu

new_image="${1:-stackweight-server:smoke}"
[ "$#" -eq 0 ] || shift
[ "$#" -gt 0 ] || set -- compose komodo
old_version=1.0.1
old_image="${OLD_SERVER_IMAGE:-ghcr.io/morpheuslord/stackweight-server:$old_version}"

root="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
project=stackweight-postgres-upgrade
postgres_16="$(sed -n 's/^ *image: \(postgres:16-.*\)$/\1/p' "$root/deploy/compose/compose.yaml")"
email=upgrade@example.com
password="upgrade-$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24)"
fernet_key="$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')"

say() { printf '\n== %s: %s\n' "$setup" "$*"; }
fail() {
  echo "FAILED: $*" >&2
  exit 1
}

# Runs Compose on the files of the version in $version, in the folder of the setup.
compose() {
  docker compose --file "$folder/compose.yaml" --project-name "$project" \
    --env-file "$work/$version.env" "$@"
}

remove() {
  compose --profile postgres-upgrade down --volumes --remove-orphans >/dev/null 2>&1 || true
}

cleanup() {
  status=$?
  if [ "$status" -ne 0 ]; then
    compose --profile postgres-upgrade ps -a || true
    compose --profile postgres-upgrade logs --no-color --tail=60 || true
  fi
  remove
  # The database files belong to the user of their container.
  docker run --rm --volume "$work:/work" --entrypoint chown "$postgres_16" \
    -R "$(id -u)" /work >/dev/null 2>&1 || true
  rm -rf "${work:?}"
  exit "$status"
}
trap cleanup EXIT INT TERM

# Puts the files of a version into the setup's folder, next to its data and secrets.
use() {
  version="$1"
  if [ "$version" = old ]; then
    git -C "$root" show "v$old_version:deploy/$setup/compose.yaml" >"$folder/compose.yaml"
  else
    cp "$root/deploy/$setup/"*.yaml "$folder/"
    [ "$setup" != compose ] || cp "$root/deploy/compose/postgres.sh" "$folder/"
  fi
}

up() {
  compose "$@" up --detach --no-build --wait --wait-timeout 300 postgres redis server worker
}

client() {
  compose exec -T server python - "$@" "$email" "$password" \
    <"$root/tools/ci/postgres_upgrade_client.py"
}

# A checksum of every byte, name, owner and mode of the PostgreSQL 16 files.
old_data() {
  docker run --rm --volume "$old_place:/old:ro" --entrypoint sh "$postgres_16" -c \
    'cd /old && { find . -exec stat -c "%n %u %a %s" {} + | sort
      find . -type f -exec cksum {} + | sort; } | cksum'
}

try() {
  setup="$1"
  folder="$work/$setup"
  mkdir -p "$folder"
  if [ "$setup" = compose ]; then
    old_place="${project}_postgres-data"
    cp "$root/deploy/compose/generate-secrets.sh" "$folder/"
    "$folder/generate-secrets.sh" >/dev/null
  else
    old_place="$folder/data/postgres"
  fi
  for version in old new; do
    if [ "$version" = old ]; then image="$old_image"; else image="$new_image"; fi
    # The Komodo file always takes the released image, so both images get a tag of that name.
    docker tag "$image" "ghcr.io/morpheuslord/stackweight-server:postgres-upgrade-$version"
    cat >"$work/$version.env" <<ENV
PUBLIC_BASE_URL=https://localhost
SERVER_PORT=18100
STACKWEIGHT_VERSION=postgres-upgrade-$version
POSTGRES_DIR=./data/postgres
POSTGRES_PASSWORD=$(printf '%s' "$password" | tr -dc 'A-Za-z0-9')
REDIS_PASSWORD=$(printf '%s' "$password" | tr -dc 'A-Za-z0-9')
SECRET_KEY_ENCRYPTION=$fernet_key
CLOUDFLARE_TUNNEL_TOKEN=unused
ENV
  done

  say "start $old_version on PostgreSQL 16, and scan a stack"
  use old
  up
  printf '%s\n%s\n' "$password" "$password" |
    compose exec -T server stackweight-server create-superadmin --email "$email" 2>/dev/null
  made="$(client make)"
  tar -C "$root/packages/core/tests/fixtures/stacks/terraform" -cf - aws_dating_app |
    compose exec -T server tar -xf - -C /tmp
  compose exec -T --env "STACKWEIGHT_AGENT_KEY=${made#* }" \
    --env STACKWEIGHT_AGENT_CONFIG=/tmp/agent.toml server \
    stackweight agent scan /tmp/aws_dating_app --project "${made%% *}" \
    --url http://127.0.0.1:8000 --allow-http
  before="$(client read)"
  echo "$before" | grep -q '"status": "done"' || fail "the scan did not finish: $before"

  say "the new version must stop, and say why"
  use new
  if up; then fail "the new version started on the data of PostgreSQL 16"; fi
  compose logs --no-color postgres >"$work/log" 2>&1
  grep "COMPOSE_PROFILES=postgres-upgrade" "$work/log" || fail "no message on what to do"
  if grep -q "ready to accept connections" "$work/log"; then fail "PostgreSQL ran"; fi
  untouched="$(old_data)"

  say "upgrade"
  if [ "$setup" = compose ]; then
    compose stop postgres
    up --profile postgres-upgrade
  else
    echo "COMPOSE_PROFILES=postgres-upgrade" >>"$work/new.env"
    up
  fi
  compose logs --no-color --no-log-prefix postgres-backup postgres-restore
  compose exec -T postgres postgres --version | grep "PostgreSQL) 19"
  [ "$(client read)" = "$before" ] || fail "the new version shows something else: $(client read)"
  [ "$(old_data)" = "$untouched" ] || fail "the old data changed"
  compose exec -T postgres pg_restore --list /var/lib/postgresql/from-16/postgres-16.dump |
    grep -q "TABLE DATA public scans" || fail "the backup has no scans"

  say "a later start, without the profile"
  sed -i '/^COMPOSE_PROFILES/d' "$work/new.env"
  compose rm --force postgres-backup postgres-restore
  up
  [ "$(client read)" = "$before" ] || fail "the data did not survive a restart"
  [ "$(old_data)" = "$untouched" ] || fail "the old data changed"

  say "go back to $old_version"
  use old
  up
  [ "$(client read)" = "$before" ] || fail "$old_version does not have its data any more"

  say "the new version must notice that PostgreSQL 16 was used again"
  use new
  if up; then fail "the new version started with data that is out of date"; fi
  compose logs --no-color postgres 2>&1 | grep "was used again" || fail "no message on why"
  remove
}

# `docker tag` needs the released image on this machine.
[ -n "${OLD_SERVER_IMAGE:-}" ] || docker pull --quiet "$old_image"
for setup in "$@"; do
  try "$setup"
done
echo "PostgreSQL upgrade test passed"

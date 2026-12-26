#!/bin/sh
# Starts PostgreSQL 19, and brings the data of PostgreSQL 16 along: Stackweight 1.0.1 and earlier
# ran on 16, and 19 cannot open its files. The compose file runs this inside three containers:
#
#   start    (postgres)          starts the database, or stops with a message when the old data
#                                was not brought along yet
#   backup   (postgres-backup)   PostgreSQL 16: copies the old files, and dumps the copy
#   restore  (postgres-restore)  PostgreSQL 19: loads the dump into a new database
#
# The last two belong to the profile postgres-upgrade and only run when it is asked for. The old
# files are mounted read-only and are never changed, so going back is always possible.
# See docs/deploy/backups-and-upgrades.md, "From PostgreSQL 16 to 19".
set -eu

mode="${1:-start}"
old=/postgres-16
new=/var/lib/postgresql
[ "$mode" != backup ] || new=/postgres-19
work="$new/from-16"             # the backup, and notes on how it was made
cluster="$new/19/docker"        # where the PostgreSQL 19 image keeps its files
incoming="$new/19/incoming"     # the new database until it is complete
guide="docs/deploy/backups-and-upgrades.md, \"From PostgreSQL 16 to 19\""

told=""

say() { echo "stackweight: $*"; }

# Stops with a message, and leaves it for the postgres container to repeat. What is half done goes,
# so a full disk has room again.
fail() {
  told=yes
  if [ "$mode" != start ]; then
    rm -rf "${work:?}/copy" "${incoming:?}" || true
    { mkdir -p "$work" && printf '%s\n' "$*" >"$work/problem"; } || true
  fi
  printf '\nstackweight: PostgreSQL 19 was not started.\n%s\nYour old data is unchanged.\nSee %s.\n\n' \
    "$*" "$guide" >&2
  exit 1
}

# A command failed on the way, such as on a full disk.
stopped() {
  status=$?
  if [ "$status" -ne 0 ] && [ -z "$told" ]; then
    trap - EXIT
    fail "The $mode step failed with exit code $status. The reason is above."
  fi
}

has_new() { [ -s "$cluster/PG_VERSION" ]; }
has_old() { [ -s "$old/PG_VERSION" ]; }
old_state() { cksum <"$old/global/pg_control"; }
as_postgres() { gosu postgres "$@"; }

# Starts a server on the files in $1 that only this container can reach.
serve() {
  echo "local all all trust" >/tmp/hba.conf
  chmod 644 /tmp/hba.conf
  as_postgres pg_ctl --pgdata="$1" --wait --timeout=600 --silent --log=/tmp/server.log \
    --options="-c listen_addresses='' -c unix_socket_directories=/tmp -c hba_file=/tmp/hba.conf \
      -c maintenance_work_mem=256MB" start || {
    cat /tmp/server.log >&2
    return 1
  }
}

query() {
  as_postgres psql --host=/tmp --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --no-psqlrc --no-align --tuples-only --quiet --set=ON_ERROR_STOP=1
}

# How many rows every table has, to check that all of them arrived.
count_rows() {
  query <<'SQL'
SELECT format('SELECT %L, count(*) FROM %I.%I', schemaname || '.' || tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
ORDER BY schemaname COLLATE "C", tablename COLLATE "C" \gexec
SQL
}

backup() {
  has_new && { say "PostgreSQL 19 already has its data, nothing to back up"; return; }
  has_old || { say "no data of PostgreSQL 16 here, nothing to back up"; return; }
  [ "$(cat "$old/PG_VERSION")" = 16 ] ||
    fail "The old data was made by PostgreSQL $(cat "$old/PG_VERSION"), and this can only read 16."
  if [ -e "$old/postmaster.pid" ] ||
    ! pg_controldata --pgdata="$old" | grep -q '^Database cluster state: *shut down$'; then
    fail "PostgreSQL 16 is still running, or was not shut down cleanly.
Go back to the version you had, start it, stop it again with \"docker compose stop\", and repeat the upgrade."
  fi
  if [ -s "$work/old-state" ] && [ "$(cat "$work/old-state")" = "$(old_state)" ]; then
    say "the backup is already there"
    return
  fi
  rm -rf "${work:?}/copy" "${work:?}/old-state"

  size="$(du -sk "$old" | cut -f1)"
  need=$((size * 3 / 2 + 1048576))
  free="$(df -Pk "$new" | awk 'NR == 2 { print $4 }')"
  [ "$free" -ge "$need" ] ||
    fail "The upgrade needs $((need / 1048576 + 1)) GB of free disk space for the new data, and there are $((free / 1048576)) GB."

  state="$(old_state)"
  mkdir -p "$work"
  chown postgres:postgres "$work"
  chmod 700 "$work"
  say "copying the old data ($((size / 1024)) MB)"
  cp -a "$old" "$work/copy"
  chown postgres:postgres "$work/copy"
  chmod 700 "$work/copy"
  if [ -e "$old/postmaster.pid" ] || [ "$(old_state)" != "$state" ]; then
    fail "PostgreSQL 16 was started while its data was copied. Stop it and repeat the upgrade."
  fi

  say "backing up"
  serve "$work/copy" || fail "PostgreSQL 16 did not start on the copy of the old data. Its log is above."
  count_rows >"$work/rows"
  as_postgres pg_dump --host=/tmp --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --format=custom --compress=zstd --file="$work/postgres-16.dump"
  as_postgres pg_ctl --pgdata="$work/copy" --wait --mode=fast --silent stop
  chmod 600 "$work/postgres-16.dump"
  rm -rf "${work:?}/copy"
  sync
  echo "$state" >"$work/old-state"
  say "backup ready: from-16/postgres-16.dump, $(($(du -sk "$work/postgres-16.dump" | cut -f1) / 1024)) MB"
}

restore() {
  has_new && { say "PostgreSQL 19 already has its data, nothing to restore"; return; }
  [ -s "$work/old-state" ] || { say "no backup of PostgreSQL 16 here, nothing to restore"; return; }
  say "making a new database"
  rm -rf "${incoming:?}"
  PGDATA="$incoming" docker-ensure-initdb.sh postgres >/tmp/init.log 2>&1 || {
    cat /tmp/init.log >&2
    fail "PostgreSQL 19 could not make a new database. Its log is above."
  }
  serve "$incoming" || fail "PostgreSQL 19 did not start on the new database. Its log is above."
  jobs="$(nproc)"
  [ "$jobs" -le 4 ] || jobs=4
  say "loading the backup"
  as_postgres pg_restore --host=/tmp --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --no-owner --exit-on-error --jobs="$jobs" "$work/postgres-16.dump" ||
    fail "The backup could not be loaded into PostgreSQL 19. The reason is above."
  count_rows >/tmp/rows
  cmp -s "$work/rows" /tmp/rows || {
    diff "$work/rows" /tmp/rows >&2 || true
    fail "The new database does not have the same rows as the old one. The differences are above."
  }
  as_postgres vacuumdb --host=/tmp --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" \
    --analyze-only --jobs="$jobs" --quiet
  as_postgres pg_ctl --pgdata="$incoming" --wait --mode=fast --silent stop
  rm -f "$work/problem"
  mv "$incoming" "$cluster"
  sync
  say "all rows of $(wc -l </tmp/rows) tables are in PostgreSQL 19"
}

start() {
  if ! has_new && has_old; then
    [ ! -s "$work/problem" ] || fail "$(cat "$work/problem")"
    fail "There is data of PostgreSQL 16 here, from Stackweight 1.0.1 or earlier, that was not brought
along yet. Start the stack once with the profile postgres-upgrade, which makes a backup first. In
Komodo, add COMPOSE_PROFILES=postgres-upgrade to the stack's environment and deploy. Elsewhere, run
  docker compose stop postgres
  docker compose --profile postgres-upgrade up -d
To stay on PostgreSQL 16, go back to the version and the compose file you had."
  fi
  if has_new && has_old && [ -s "$work/old-state" ] &&
    [ "$(cat "$work/old-state")" != "$(old_state)" ]; then
    fail "The data of PostgreSQL 16 was used again after it was brought along, so 16 and 19 now differ.
To keep what 19 has, move the old data away. To bring the old data along again, move away what 19 has."
  fi
  exec docker-entrypoint.sh postgres
}

trap stopped EXIT
case "$mode" in
  backup | restore | start) "$mode" ;;
  *)
    told=yes
    echo "usage: postgres.sh start|backup|restore" >&2
    exit 2
    ;;
esac

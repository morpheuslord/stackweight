#!/bin/sh
# Create the secret files that compose.yaml mounts, in ./secrets next to this script.
#
#   ./generate-secrets.sh
#
# Existing files are kept, so running it again is safe. The folder is readable only by you
# (mode 700). The files inside are mode 644 because each container reads them as its own
# user (the server as 10001, PostgreSQL as 70, Redis as 999); the folder mode keeps other
# users on the host out.
set -eu

cd "$(dirname "$0")"
mkdir -p secrets
chmod 700 secrets

random_text() {
  LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c "$1"
}

# A Fernet key: 32 random bytes, URL-safe base64.
fernet_key() {
  head -c 32 /dev/urandom | base64 | tr '+/' '-_'
}

write_secret() {
  if [ -e "secrets/$1" ]; then
    echo "kept    secrets/$1"
    return
  fi
  (umask 077 && printf '%s\n' "$2" >"secrets/$1")
  chmod 644 "secrets/$1"
  echo "created secrets/$1"
}

read_secret() {
  if [ -e "secrets/$1" ]; then
    head -n 1 "secrets/$1"
  fi
}

write_secret postgres_password "$(random_text 32)"
write_secret redis_password "$(random_text 32)"
write_secret secret_key_encryption "$(fernet_key)"

postgres_password="$(read_secret postgres_password)"
redis_password="$(read_secret redis_password)"
write_secret database_url "postgresql://stackweight:${postgres_password}@postgres:5432/stackweight"
write_secret redis_url "redis://:${redis_password}@redis:6379/0"
write_secret redis.conf "requirepass ${redis_password}"

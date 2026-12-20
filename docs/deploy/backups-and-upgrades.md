# Backups and upgrades

Run the commands on this page from `deploy/compose`. Volume names assume the default
project name, `stackweight`.

## What to back up

| What | Where | Why |
|---|---|---|
| The database | `postgres` service | Users, organisations, projects, scans and settings. |
| Uploads | `stackweight_uploads` volume | Uploaded stacks waiting for, or kept after, parsing. |
| Secrets | `./secrets` folder | The encryption key and the database and Redis passwords. Without the key, stored second-factor secrets cannot be read. |
| Settings | `.env` | Your configuration. |

Redis holds sessions, rate limits and queued jobs. It does not need a backup: if it is lost,
people sign in again and queued jobs have to be started again. Caddy's volumes hold its
certificates, which it requests again when they are missing.

Keep the secrets folder and the database dump in different places, or encrypt the backup,
since together they are everything needed to read the data.

## Back up

```sh
mkdir -p backups
docker compose exec -T postgres \
  pg_dump --username=stackweight --dbname=stackweight --format=custom \
  > "backups/stackweight-$(date +%F).dump"
docker run --rm -v stackweight_uploads:/data:ro -v "$PWD/backups":/backup alpine:3 \
  tar -czf "/backup/uploads-$(date +%F).tar.gz" -C /data .
tar -czf "backups/secrets-$(date +%F).tar.gz" secrets .env
```

`pg_dump` takes a consistent snapshot while the stack keeps running. Run these from a cron
job or a systemd timer for daily backups.

## Restore

Stop the API and the worker first, so nothing holds a connection to the old schema while
the dump is loaded:

```sh
docker compose stop server worker
docker compose exec -T postgres \
  pg_restore --username=stackweight --dbname=stackweight --clean --if-exists --no-owner \
  < backups/stackweight-2026-12-20.dump
docker run --rm -v stackweight_uploads:/data -v "$PWD/backups":/backup:ro alpine:3 \
  tar -xzf /backup/uploads-2026-12-20.tar.gz -C /data
docker compose up -d
```

To restore on a new machine, put the `secrets` folder and `.env` back first, then create
the containers and volumes and start only the database:

```sh
docker compose create
docker compose start postgres
```

Run the `pg_restore` and `tar` commands above, then start everything with
`docker compose up -d`. The passwords in the restored
`secrets` folder must be the ones the dump was taken with.

## Upgrade

Take a backup first. Then:

```sh
git pull
docker compose build
docker compose up -d
```

With published images, use `docker compose pull` in place of `git pull` and
`docker compose build`, after setting `STACKWEIGHT_VERSION` in `.env` to the new version.

The API applies database migrations when it starts, before it serves requests, and the
worker starts only once the API is healthy. Watch it with:

```sh
docker compose logs -f server
```

To run migrations yourself instead, set `MIGRATE_ON_START=false` in `.env` and run
`docker compose run --rm server migrate` before `docker compose up -d`.

Read the changelog before upgrading: it lists changes that need action.

## Roll back

Migrations only move forward. To go back to an older version, restore the backup you took
before the upgrade, then start the older images.

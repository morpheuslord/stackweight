# Backups and upgrades

Run the commands on this page from `deploy/compose`, with the stack running. For the Komodo stack see
[the commands at the end](#the-komodo-stack).

## What to back up

| What | Where | Why |
| --- | --- | --- |
| The database | `postgres` service | Users, organisations, projects, scans and settings. |
| Uploads | `uploads` volume | Uploaded stacks waiting for, or kept after, parsing. |
| Secrets | `./secrets` folder | The encryption key and the database and Redis passwords. Without the key, stored second-factor secrets and the saved AI key cannot be read. |
| Settings | `.env`, and `compose.yaml` if you changed it | Your configuration. |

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
docker compose exec -T worker tar -czf - -C /data/uploads . \
  > "backups/uploads-$(date +%F).tar.gz"
tar -czf "backups/secrets-$(date +%F).tar.gz" secrets .env compose.yaml
```

`pg_dump` takes a consistent snapshot while the stack keeps running. Run these from a cron
job or a systemd timer for daily backups.

Most of the database is price rows, which can be downloaded again. With every region loaded, leave
them out to keep the dump small:

```sh
docker compose exec -T postgres \
  pg_dump --username=stackweight --dbname=stackweight --format=custom \
  --exclude-table-data=prices > "backups/stackweight-$(date +%F).dump"
```

After restoring such a dump, [load the prices again](#load-the-prices-again).

## Restore

Stop everything that uses the database first, so nothing works on it while the dump is loaded:

```sh
docker compose stop server worker pricing-worker scheduler
docker compose exec -T postgres \
  pg_restore --username=stackweight --dbname=stackweight --clean --if-exists --no-owner \
  < backups/stackweight-2026-12-20.dump
docker compose run --rm --no-deps -T worker tar -xzf - -C /data/uploads \
  < backups/uploads-2026-12-20.tar.gz
docker compose up -d
```

`pg_restore` prints nothing when all went well. What was added since the backup is gone; files of
later uploads stay in the volume and are not used.

### On a new machine

Get the repository as in [Run Stackweight with Docker Compose](homelab.md#set-up), but do not run
`generate-secrets.sh`: the passwords must be the ones the backup was taken with. Put the files back and
start only the database:

```sh
mkdir -p backups                  # copy the three backup files here
tar -xzf backups/secrets-2026-12-20.tar.gz
docker compose up -d --wait postgres
```

Then run the `pg_restore` and `tar` commands above and start everything with `docker compose up -d`, or
`docker compose --profile tls up -d` with Caddy. Check that you can sign in, and open a scan.

### Load the prices again

This is only needed after restoring a dump without price rows. The prices still count as loaded, so
nothing downloads them before the next nightly refresh, and new estimates show costs as Unknown until
then. Start a download at once with **Pull now** under **Instance administration**, **Prices**, or
from the shell:

```sh
docker compose exec pricing-worker stackweight-server pricing refresh aws
docker compose exec pricing-worker stackweight-server pricing refresh azure
docker compose restart scheduler
```

## Upgrade

Read the [changelog](../project/changelog.md) first: it lists changes that need action. Take a backup.
Then:

```sh
git pull
docker compose pull
docker compose up -d
```

`git pull` brings changes of `compose.yaml` and `.env.example`; compare your `.env` with the new
example for settings you may want. If you set a version in `STACKWEIGHT_VERSION`, change it before
`docker compose pull`. If you build the images yourself, run `docker compose build` in place of
`docker compose pull`. With Caddy, add `--profile tls` to the last command.

The API applies database migrations when it starts, before it serves requests, and the
worker starts only once the API is healthy. Watch it with:

```sh
docker compose logs -f server
```

To run migrations yourself instead, set `MIGRATE_ON_START=false` in `.env` and run this before
`docker compose up -d`. It ends with `Database schema is up to date.`

```sh
docker compose run --rm server migrate
```

The version that runs is shown by:

```sh
docker compose exec server python -c "import stackweight; print(stackweight.__version__)"
```

### From 1.0.1

The scans of each project become the history of its branch `main`, in number order, and the newest
500 of them are compared with one another in the background. See
[See what changed between scans](../getting-started/history.md).

### Secrets in scans from 1.0.1 and earlier

Up to 1.0.1 a parsed result kept the values the code sets: the defaults of `sensitive` variables,
passwords written in the code, environment variables and the text of start scripts. Agents sent them, and
the server stored them in its database, where everybody who may read the project's results could
download them. From 1.0.2 on they are hidden first, but **upgrading does not change scans that are already
stored**, nor backups. If your code held secrets:

1. Upgrade the server and the agents. A 1.0.2 server also hides what an older agent sends.
2. Change the passwords, keys and tokens that were in the code. This is the step that counts: deleting a copy
   does not make a secret unknown again.
3. Scan again, then [delete](../getting-started/web.md#managing-scans) the older scans. Their stored results go with
   them. The project's history then starts at the new scan.
4. Delete backups and `ParsedStack` files made before, or keep them as safe as the code.

## Roll back

Migrations only move forward. To go back to an older version, set `STACKWEIGHT_VERSION` to it, check out
the files that belong to it (`git checkout v1.0.1`), and [restore](#restore) the backup you took before
the upgrade.

## The Komodo stack

[That stack](komodo.md) keeps its data in host folders. Its containers are called
`stackweight-postgres-1` and so on, unless the stack has another name. On the Docker host:

```sh
docker exec stackweight-postgres-1 \
  pg_dump --username=stackweight --dbname=stackweight --format=custom > stackweight.dump
```

Copy `UPLOADS_DIR` with it, and keep the stack's environment, above all `SECRET_KEY_ENCRYPTION`. Do not
copy `POSTGRES_DIR` while the database runs: such a copy may not start.

To restore, stop `server`, `worker`, `pricing-worker` and `scheduler`, load the dump, and start them
again:

```sh
docker exec -i stackweight-postgres-1 \
  pg_restore --username=stackweight --dbname=stackweight --clean --if-exists --no-owner \
  < stackweight.dump
```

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

Check that the dump can be read (the first command then prints nothing), stop everything that uses the database, so nothing works on it while the dump is
loaded. The database is emptied first, because a newer version may have added tables that the dump does not know:

```sh
docker compose exec -T postgres pg_restore --list < backups/stackweight-2026-12-20.dump > /dev/null
docker compose stop server worker pricing-worker scheduler
docker compose exec -T postgres dropdb --username=stackweight --maintenance-db=template1 --force stackweight
docker compose exec -T postgres createdb --username=stackweight --maintenance-db=template1 stackweight
docker compose exec -T postgres \
  pg_restore --username=stackweight --dbname=stackweight --no-owner \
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

Then run the `dropdb`, `createdb`, `pg_restore` and `tar` commands above and start everything with `docker compose up -d`, or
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

### From 1.0.2 to 1.1.0

Take a [backup](#back-up) first: without one there is no way [back to 1.0.2](#from-110-back-to-102). Then change the version
and start the stack again. The server adds the new tables of the security map when it starts; your data stays as it is.
Leave `COMPOSE_PROFILES=postgres-upgrade` out.

No new setting is needed. The compose file has a new optional container, [the cloud scanner](security-scan.md), which starts
only with the profile `security-scan`. Put the new file in place, with your own edits, if you want to use it.

The newest scan of each open branch and the live one [are computed again](#what-to-scan-again-after-an-upgrade) in the
background, and the history of the project says so on the scan. Three things can change:

- **What it costs**, where a usage figure was missing. 1.0.2 left such a charge out; 1.1.0
  [works the figure out](../getting-started/estimate.md#figures-nobody-gave), and the total says how much of it that is. With a
  load definition or your own figures the cost mostly stays the same. New prices come with the next price pull.
- **How many users it holds**, which can go up, because work that is always there and idle functions are counted as they are.
- **A project that was counted twice.** When a zip was uploaded and the same code was then sent from a terminal, 1.0.2 took
  them for two deployments and added both up. The upgrade leaves the project as it is. Run `stackweight push` once with
  the new command in that repository: one deployment stays, and the total goes down by what the second copy added.

### Between test releases

From 1.1.0.dev1 to 1.1.0.dev2 only the version changes: set `STACKWEIGHT_VERSION=1.1.0.dev2` and start the stack again. The
settings of a cloud scanner in `.env` go on working, and the last security map stays until you read the cloud again. Going back
needs the backup from before, as from [1.1.0 to 1.0.2](#from-110-back-to-102).

### What to scan again after an upgrade

For cost and load, nothing. About a minute after a new version starts, the server computes the newest scan of each open branch
and the live one again. Older scans keep the figures of the version that computed them.

It computes them from what was read out of your code when you sent it, and does not read the code itself again: a terminal sends no
code, and an uploaded zip is deleted once it is read. So where a new version reads files better, a project shows it only after a
new `stackweight push` with the new command, or a new upload.

From 1.1.0.dev1 to 1.1.0.dev2 nothing is read differently, so only a project that is still counted twice needs its one push.
From 1.0.2 to 1.1.0, scan a project again when it

- **was counted twice**, because a zip was uploaded and the same code then sent from a terminal: `stackweight push`, once;
- **uses Twingate or Tailscale** in Terraform, for their price and for who gets in through them;
- **writes policies with `data.aws_iam_policy_document`**, for what they allow under **Access** and in the security map;
- **uses the security map and `ignore_changes`**, so that a setting Terraform leaves alone is no difference;
- **has tags in CloudFormation, or on Auto Scaling groups in Ansible**, that a load definition selects by;
- **has a file that 1.0.2 stopped at or left out**, such as a CloudFormation parameter file written as a list.

Not sure? Run `stackweight push` with the new command. It makes a new scan when it reads something differently, and says
`Nothing changed` when it doesn't.

### From PostgreSQL 16 to 19

Stackweight 1.0.1 and earlier ran on PostgreSQL 16. From 1.0.2 on it is 19, which cannot open the old
files. Bringing the data along is one extra start. It makes a backup, loads it into a new database, and
checks that every table has as many rows as before. Your old data is only read, so you can
[go back](#roll-back).

It needs free disk space of about 1.5 times the size of the old database, plus 1 GB. Without it, or when
anything else goes wrong, it stops, says why, and has changed nothing.

#### With Docker Compose

```sh
git pull
docker compose pull
docker compose stop
docker compose --profile postgres-upgrade up -d
```

With Caddy, add `--profile tls` to the last command. When you can sign in and your projects are there,
remove the two containers that did the work:

```sh
docker compose rm postgres-backup postgres-restore
```

#### With Komodo

1. Replace the compose file with the new `deploy/komodo/compose.yaml`, with your own edits.
2. In the environment, set `STACKWEIGHT_VERSION=1.0.2` and add the line
   `COMPOSE_PROFILES=postgres-upgrade`. Leave `POSTGRES_DIR` as it is.
3. Deploy. If Komodo gives up waiting on a large database, the work goes on. Deploy again, and it picks
   up where it is.
4. Sign in, and check that your projects are there. Take the `COMPOSE_PROFILES` line out and deploy
   again, then remove the two containers that did the work, with your stack's name in front:

    ```sh
    docker rm stackweight-postgres-backup-1 stackweight-postgres-restore-1
    ```

#### Where everything is

If you start the new version without the profile, `postgres` stops with a message that says to use it. To read what
happened, look at the logs of `postgres-backup`, `postgres-restore` and `postgres`.

| | Docker Compose | Komodo |
| --- | --- | --- |
| Old data, unchanged | volume `postgres-data` | `POSTGRES_DIR` |
| New data | volume `postgres-19-data` | `POSTGRES_DIR` with `-19` added |
| The backup | `from-16/postgres-16.dump` in the new volume | `from-16/postgres-16.dump` in the new folder |

Once you are sure you will not go back, you can delete the old folder's content or the old volume, and
the `from-16` folder, to free the space. Stackweight never deletes them.

If you run your own PostgreSQL through `DATABASE_URL`, nothing changes: 16 and newer work.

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

1. Upgrade the server and the agents. A newer server also hides what an older agent sends.
2. Change the passwords, keys and tokens that were in the code. This is the step that counts: deleting a copy
   does not make a secret unknown again.
3. Scan again, then [delete](../getting-started/web.md#managing-scans) the older scans. Their stored results go with
   them. The project's history then starts at the new scan.
4. Delete backups and `ParsedStack` files made before, or keep them as safe as the code.

## Roll back

Migrations only move forward. To go back to an older version, set `STACKWEIGHT_VERSION` to it, check out
the files that belong to it (`git checkout v1.0.1`), and [restore](#restore) the backup you took before
the upgrade.

### From 1.1.0 back to 1.0.2

1.0.2 does not start on a database that 1.1.0 or one of its test releases has used: its server stops with `Can't locate revision`,
because it does not know the newer tables. So [restore](#restore) the backup from before the upgrade:

1. Stop `server`, `worker`, `pricing-worker` and `scheduler`.
2. Load the backup, as [Restore](#restore) or [the Komodo stack](#the-komodo-stack) shows.
3. Set `STACKWEIGHT_VERSION=1.0.2` and start the stack.

What was added since the backup is gone. If the backup has no price rows, [load the prices again](#load-the-prices-again).

### From 1.0.2 or newer back to 1.0.1 or earlier

From 1.0.2 or newer back to 1.0.1 or earlier you need no backup, because the data of PostgreSQL 16 is still where
it was. Put the old version and the old compose file back and start the stack, on Komodo without the
`COMPOSE_PROFILES` line. What was added since the upgrade is not there, but stays in the new volume or
folder.

If you upgrade again after that, the two databases differ, and the new version stops and says so. To keep what
1.0.1 has now, rename the new folder (or remove the volume `postgres-19-data`) and do the upgrade
again. To keep what the newer version had, move the old data away instead.

## The Komodo stack

[That stack](komodo.md) keeps its data in host folders. Its containers are called
`stackweight-postgres-1` and so on, unless the stack has another name. On the Docker host:

```sh
docker exec stackweight-postgres-1 \
  pg_dump --username=stackweight --dbname=stackweight --format=custom > stackweight.dump
```

Copy `UPLOADS_DIR` with it, and keep the stack's environment, above all `SECRET_KEY_ENCRYPTION`. Do not
copy the PostgreSQL folder while the database runs: such a copy may not start.

To restore, check that the dump can be read, stop `server`, `worker`, `pricing-worker` and `scheduler`, empty the database,
load the dump, and start them again:

```sh
docker exec -i stackweight-postgres-1 pg_restore --list < stackweight.dump > /dev/null
docker exec stackweight-postgres-1 dropdb --username=stackweight --maintenance-db=template1 --force stackweight
docker exec stackweight-postgres-1 createdb --username=stackweight --maintenance-db=template1 stackweight
docker exec -i stackweight-postgres-1 \
  pg_restore --username=stackweight --dbname=stackweight --no-owner \
  < stackweight.dump
```

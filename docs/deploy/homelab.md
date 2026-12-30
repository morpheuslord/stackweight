# Run Stackweight with Docker Compose

This page sets up the web app and its API on one machine: a homelab server, a small VM or a NAS that
runs Docker. Everything lives in `deploy/compose` in the repository. For a stack you paste into a UI,
or one published through a Cloudflare Tunnel, see [Komodo and Cloudflare Tunnel](komodo.md).

## Quick start

On a machine with Docker, git and nothing else on ports 80 and 443, this runs everything at
`https://localhost`:

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight/deploy/compose
cp .env.example .env
./generate-secrets.sh
docker compose pull
docker compose --profile tls up -d
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

Then open `https://localhost`, accept the certificate and sign in. To reach it from other machines, set
`PUBLIC_BASE_URL` and `SITE_ADDRESS` in `.env` first. The rest of this page explains each step.

The images are the signed ones published for each release
(`ghcr.io/morpheuslord/stackweight-server` and `stackweight-web`, amd64 and arm64).
[Verifying releases](../verifying-releases.md) shows how to check them.

## What runs

| Service | Image | Purpose |
| --- | --- | --- |
| `server` | `stackweight-server` | HTTP API on port 8000. Applies database migrations when it starts. |
| `worker` | `stackweight-server` | Background jobs (parsing and evaluation). Has no internet access. |
| `pricing-worker` | `stackweight-server` | Downloads provider price lists and imports uploaded price snapshots. |
| `scheduler` | `stackweight-server` | Queues the price refreshes on the `PRICING_REFRESH_CRON` schedule, and a look at the alerts every hour. Talks only to Redis and PostgreSQL. |
| `web` | `stackweight-web` | The web app on port 3000 (Next.js). |
| `postgres` | `postgres:19-alpine` | Database. |
| `redis` | `redis:8-alpine` | Sessions, rate limits and the job queue. |
| `caddy` | `caddy:2-alpine` | Optional HTTPS front door, in the `tls` profile. |
| `security-scanner` | `stackweight-scanner` | Optional, in the `security-scan` profile: [reads your running cloud](security-scan.md) for the security map. |

Data is kept in named volumes: `postgres-19-data`, `redis-data`, `uploads`, and for Caddy
`caddy-data` and `caddy-config`. With the default project name they appear as
`stackweight_postgres-19-data` and so on in `docker volume ls`. `postgres-data` belongs to version 1.0.1
and earlier, and stays empty on a new installation.

The API, the workers, the scheduler and the web app run as user 10001 with a read-only root
file system, no Linux capabilities and `no-new-privileges`. PostgreSQL and Redis sit on an
internal network with no route to the internet; the worker and the scheduler are only on that
network. So the service that reads uploaded stacks cannot reach out.

The `server` container can. It calls out only for what you switch on: single sign-on, outgoing mail and
[AI explanations](ai-explanations.md).

## Requirements

- Docker Engine 24 or newer with the Compose plugin (`docker compose version` shows 2.24 or
  newer).
- About 2 GB of free memory and 2 GB of disk for the images.
- Disk for the prices: about 70 GB with the defaults, which keep three downloads of every AWS region
  and need room for a fourth. Set `PRICING_REGIONS` to the regions you use (half a GB each) or
  `PRICING_KEEP_SNAPSHOTS=1` when that is too much; see [Prices](#prices).
- `git`, to get the repository.

## Set up

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight/deploy/compose
cp .env.example .env
./generate-secrets.sh
```

The images are those of the newest release, since `STACKWEIGHT_VERSION` in `.env` is `latest`. To stay on
one version, set it there, such as `STACKWEIGHT_VERSION=1.0.2`, and take the files that belong to it with
`git checkout v1.0.2`.

`generate-secrets.sh` creates `./secrets` with the PostgreSQL and Redis passwords, the
encryption key and the connection URLs. The folder is readable only by you. Running the
script again keeps the files that exist. Keep a copy of this folder with your backups: the
encryption key protects stored second-factor secrets, and without it they cannot be read.

Edit `.env`. The one setting you must check is `PUBLIC_BASE_URL`, the address people type in
the browser, such as `https://stackweight.home.arpa`. Every line in `.env` is also passed to
the server, so any server setting listed there can be changed in the same file. Do not put
`DATABASE_URL`, `REDIS_URL` or `SECRET_KEY_ENCRYPTION` in `.env`: they come from the secret
files, and the server refuses a setting given both ways.

## Get the images

```sh
docker compose pull
```

To run what is on `main` before it is released, or your own changes, build them instead:

```sh
docker compose build
```

This builds `stackweight-server` and `stackweight-web` from the repository and tags them
with the names and `STACKWEIGHT_VERSION` from `.env`.

If your network intercepts TLS (a proxy with its own certificate authority), pass the
authority's certificate as a build secret and build from the repository root. The
certificate is used for downloads during the build and is not stored in the image:

```sh
cd ../..
docker build --secret id=build_ca,src=/path/to/ca.pem -f docker/server.Dockerfile \
  -t ghcr.io/morpheuslord/stackweight-server:latest .
docker build --secret id=build_ca,src=/path/to/ca.pem -f docker/web.Dockerfile \
  -t ghcr.io/morpheuslord/stackweight-web:latest .
```

## Start

Pick one of two ways in.

### With Caddy

Caddy (the `tls` profile) listens on ports 80 and 443 and sends `/api/*` to the API and everything else
to the web app, so the browser sees one address. Set `SITE_ADDRESS` in `.env`:

- a public DNS name that points at this machine: Caddy gets a Let's Encrypt certificate.
  Ports 80 and 443 must be reachable from the internet.
- a LAN name or an IP address (`stackweight.home.arpa`, `192.168.1.20`): Caddy issues the
  certificate from its own local authority. Every device has to find the name: add it to your
  router's DNS or to the hosts file.

```sh
docker compose --profile tls up -d
```

`PUBLIC_BASE_URL` has to be the same address with `https://` in front, and with the port when
`HTTPS_PORT` is not 443.

Browsers warn about a certificate from Caddy's own authority until you trust its root on the device.
Copy it out with:

```sh
docker compose --profile tls cp caddy:/data/caddy/pki/authorities/local/root.crt .
```

Use the profile on every later command too (`up`, `down`, `ps`), or put `COMPOSE_PROFILES=tls` in
`.env` once.

### Behind a reverse proxy

With Traefik, nginx, Nginx Proxy Manager or another Caddy in front, start without the profile. The web
app listens on `127.0.0.1:3000` and the API on `127.0.0.1:8000`. See [Behind a reverse proxy](reverse-proxy.md).

```sh
docker compose up -d
```

### Check that it runs

`docker compose ps` shows each service as `healthy` when it is ready. The API also answers
`GET /readyz` with the state of the database and Redis:

```sh
curl http://127.0.0.1:8000/readyz
# {"status":"ok","database":"ok","redis":"ok","evaluation":"ok"}
```

## Create the first administrator

```sh
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

The command asks for the password twice (12 characters or more) and answers
`Created administrator you@example.com.` Sign in to the web app with this account.

The account administers the instance: prices, users, organisations, mail and AI. To work with stacks,
create an organisation (you become its owner) and a project in it, and upload a zip of your
code. Other people join through invitations; [Access control](../rbac.md) says what each role may do.
[Use the web app](../getting-started/web.md) goes on from here.

To look at the web app without a server, build its image with `--build-arg STACKWEIGHT_MOCK=1`: it then
shows a sample stack, accepts any email with the password `correct horse battery staple` and calls no
API.

## Settings for small machines

| Setting in `.env` | Default | What it does |
| --- | --- | --- |
| `WORKER_MEM_LIMIT` | `2g` | Memory limit of the worker container. |
| `WORKER_PROCESSES` | `2` | Worker processes. Use 1 on a Raspberry Pi. |
| `WORKER_THREADS` | `1` | Threads per worker process. |
| `API_WORKERS` | `1` | API processes. One is enough for [about 25 people at the same time](../benchmarks/speed.md); each more takes about 600 MB. |
| `EVAL_WORKERS` | `0` | Processes that work out what people edit in the workspace; `0` is one per CPU. Use 1 or 2 when memory is short. |
| `PRICING_WORKER_MEM_LIMIT` | `1g` | Memory limit of the pricing worker container. |
| `PRICING_WORKER_PROCESSES` | `1` | Pricing worker processes. |
| `PRICING_WORKER_THREADS` | `1` | Threads per pricing worker process. |
| `SCHEDULER_MEM_LIMIT` | `256m` | Memory limit of the scheduler container. |
| `MAX_UPLOAD_BYTES` | `209715200` | Largest upload (200 MiB). |

After a change to `.env`, run `docker compose up -d` again. Every other setting is in
[Server configuration](../reference/server-configuration.md).

## Prices

Estimates use the prices of the active price snapshot in PostgreSQL. Two services keep it
current:

- `scheduler` sends a refresh message for every provider with published prices every day at 02:00 UTC
  (`PRICING_REFRESH_CRON` in `.env`, a five-field cron expression in UTC); GCP needs a
  pricing API key. When it starts it also queues a download for each provider that has no prices yet.
- `pricing-worker` serves the `pricing` queue: it runs those refreshes, the ones started
  with `POST /api/v1/pricing/refresh`, and imports of snapshot files uploaded with
  `POST /api/v1/pricing/import` (read from the `uploads` volume). It reaches PostgreSQL and
  Redis on the internal network and the internet on a second network, `egress`, which no
  other service joins. It needs outbound HTTPS to:
    - `pricing.us-east-1.amazonaws.com` for AWS,
    - `prices.azure.com` for Azure,
    - `cloudbilling.googleapis.com` for GCP, with an API key,
    - `raw.githubusercontent.com` and `www.cloudflare.com` for Cloudflare,
      `raw.githubusercontent.com` for Supabase and Neon, `vercel.com`, `netlify.com`,
      `www.mongodb.com`, `upstash.com`, `www.twingate.com` and `tailscale.com`: their pricing pages, a few dozen in all.

AWS and Azure prices are downloaded for every region unless `PRICING_REGIONS` in `.env`
narrows them. All regions take about half an hour for AWS and five minutes for Azure, and about 17 GB
of PostgreSQL disk for AWS and 1 GB for Azure per kept download, with room for one more while a refresh
runs (`PRICING_KEEP_SNAPSHOTS`, 3 by default, is how many are kept). The
[Komodo guide](komodo.md#prices) has the measured figures. When prices change, the baselines
of done scans priced with older prices (or none) are evaluated again in the background.

For GCP prices you need a free Cloud Billing API key; the
[Komodo guide](komodo.md#google-cloud-prices) shows how to create one. Either set
`GCP_PRICING_API_KEY` in `.env`, or write the key to `secrets/gcp_pricing_api_key` and
uncomment the `gcp_pricing_api_key` lines in `compose.yaml` (the `GCP_PRICING_API_KEY_FILE`
line and the entries in both secret lists); not both. Without a key, GCP resources stay
unpriced and the scheduler skips GCP.

See **Instance administration**, **Prices** in the web app for each provider's state, a **Pull now**
button, the failure reason of a pull that did not work, and a search over the rows.

### Without internet access

The refreshes then fail and the last active prices stay in use. Get a snapshot file on a machine that
has access: download `stackweight-prices-aws-X.Y.Z.jsonl.gz` or the Azure one from a
[release](https://github.com/morpheuslord/stackweight/releases), or make one with the command line for
the services and regions you use
([which services to name](../getting-started/estimate.md#which-services-to-name)):

```sh
stackweight prices fetch aws --region eu-west-1 --out aws.jsonl.gz \
  --service AmazonEC2 --service AmazonRDS --service AmazonS3 --service AmazonVPC --service AWSDataTransfer
```

Import it under **Instance administration**, **Prices**, **Import a snapshot file**. The pricing worker
loads it, which needs no internet access. Or from the shell, in `deploy/compose`, with a file that
others may read (`chmod 644 aws.jsonl.gz`):

```sh
docker compose run --rm --no-deps -v "$PWD/aws.jsonl.gz:/prices.jsonl.gz:ro" \
  pricing-worker stackweight-server pricing import /prices.jsonl.gz
```

```text
Activated aws snapshot 01a2ae0b-53cf-7d67-96fd-0db6fc404c67 with 403634 rows; removed 0 older snapshots.
The newest scans are worked out again with these prices.
```

One AWS region takes about 40 seconds.

A file with far fewer rows than the active prices is refused, so that a broken download cannot replace
good prices:

```text
The snapshot was not imported: AWSELB has 0 rows, down from 17; more than 20 percent fewer; ...
```

When that is what you want, say from every region to one, add `--force`, or tick the box for it in the
web app.

## Single sign-on

People can sign in through your OpenID Connect provider (Authentik, Keycloak, Authelia, Pocket ID,
Google and others), beside or instead of a password.

1. Register a confidential web client at the provider. The redirect URI is `PUBLIC_BASE_URL` with
   `/api/v1/auth/oidc/callback` after it, such as
   `https://stackweight.example.com/api/v1/auth/oidc/callback`. The flow is the authorisation code flow
   with PKCE, and the scopes are `openid`, `email` and `profile`.
2. In `.env`, set the issuer and the client id. The issuer is the address under which the provider
   serves `/.well-known/openid-configuration`; its endpoints have to be `https`:

    ```sh
    OIDC_ISSUER=https://id.example.com
    OIDC_CLIENT_ID=stackweight
    ```

3. Write the client secret to `secrets/oidc_client_secret` (`chmod 644`, like the other files there).
   In `compose.yaml`, uncomment the `OIDC_CLIENT_SECRET_FILE` line, the `oidc_client_secret` entry under
   `x-server-secrets`, and the `oidc_client_secret:` lines under `secrets:` at the end.
4. Run `docker compose up -d`. The sign-in page now has a single sign-on button. The three settings go
   together: with only some of them the server does not start.

Who gets in:

- Somebody with an account is matched by their email. The provider has to send it with
  `email_verified` true.
- Somebody without an account is refused, unless an organisation allows it: its owner or an admin turns
  on *People who sign in with single sign-on join as members* in the organisation's **Settings**. A new
  account then joins every organisation that has this on.

| The sign-in page says | What to do |
| --- | --- |
| The identity provider did not complete the sign-in | See the `sso_failed` line in `docker compose logs server`; its `detail` names the cause, such as a wrong issuer or client secret |
| Your identity provider has not confirmed your email address | Mark the address as verified at the provider, or have it send the `email_verified` claim |
| There is no Stackweight account for you yet | Invite the person, or allow sign-up as above |
| It took too long or was started in another browser | Start again; an attempt is good for ten minutes |

The `server` container needs to reach the provider. If it cannot, the single sign-on button gives an
error page and the log says `cannot read https://.../.well-known/openid-configuration`.

## Mail

Outgoing mail for invitations and password resets works the same way: pick a provider in
`.env`, put its password or key in `secrets/smtp_password` or `secrets/resend_api_key`, and uncomment
its lines in `compose.yaml`. [Email](email.md) has the steps for Gmail, Resend and other SMTP servers.

## Metrics

The API answers `GET /metrics` in the Prometheus format, to the addresses in `METRICS_ALLOWED_CIDRS`
only; others get 403. A request to `127.0.0.1:8000` on the host reaches the container from the frontend
network's gateway, so allow that network in `.env` and scrape the published port:

```sh
METRICS_ALLOWED_CIDRS=["127.0.0.1/32","172.30.250.0/24"]
```

```sh
curl http://127.0.0.1:8000/metrics
```

There are `stackweight_http_requests_total` and `stackweight_http_request_duration_seconds`, by method,
route and status, and `stackweight_evaluation_duration_seconds` for the evaluations people start.
Caddy does not route `/metrics`.

## When something does not work

| What you see | What to do |
| --- | --- |
| A container restarts or stays `unhealthy` | `docker compose logs server`. A setting that is missing or wrong is named at the end of the message, such as `MAIL_PROVIDER=gmail needs SMTP_USERNAME` |
| `set PUBLIC_BASE_URL in .env` | There is no `.env` next to `compose.yaml`, or the setting is empty |
| `set DATABASE_URL or DATABASE_URL_FILE, not both` | A secret is also in `.env`; take it out there |
| Signing in brings you back to the sign-in page | The page was opened over plain HTTP. The cookies are `Secure`, so use the `https://` address |
| `password authentication failed for user "stackweight"` | The database was created with other secrets. Put the old `secrets` folder back, or start anew with `docker compose down -v`, which deletes all data |
| `Pool overlaps with other one on this address space` | Another network uses `172.30.250.0/24`. Set another `FRONTEND_SUBNET` |
| Costs stay Unknown | The first price download is not done or failed; see **Instance administration**, **Prices**, and `docker compose logs pricing-worker` |
| You forgot the administrator's password | `docker compose exec server stackweight-server reset-password --email you@example.com` |

## Stop and remove

```sh
docker compose --profile tls down        # stops the stack, keeps the data
docker compose --profile tls down -v     # also deletes every volume: all data is gone
```

Next: [backups and upgrades](backups-and-upgrades.md).

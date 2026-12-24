# Run Stackweight with Docker Compose

This page sets up Stackweight on one machine: a homelab server, a small VM or a NAS that runs
Docker. Everything lives in `deploy/compose` in the repository.

!!! note "Images"
    The compose file uses the signed images published for each release
    (`ghcr.io/morpheuslord/stackweight-server` and `stackweight-web`, amd64 and arm64). You can
    also build them from the repository (one command, shown below). The web app talks to the
    API on the same origin.

## What runs

| Service | Image | Purpose |
|---|---|---|
| `server` | `stackweight-server` | HTTP API on port 8000. Applies database migrations when it starts. |
| `worker` | `stackweight-server` | Background jobs (parsing and evaluation). Has no internet access. |
| `pricing-worker` | `stackweight-server` | Downloads provider price lists and imports uploaded price snapshots. The only container with outbound internet access. |
| `scheduler` | `stackweight-server` | Queues a price refresh on the `PRICING_REFRESH_CRON` schedule. Talks only to Redis. |
| `web` | `stackweight-web` | The web app on port 3000 (Next.js). |
| `postgres` | `postgres:16-alpine` | Database. |
| `redis` | `redis:8-alpine` | Sessions, rate limits and the job queue. |
| `caddy` | `caddy:2-alpine` | Optional HTTPS front door, in the `tls` profile. |

Data is kept in named volumes: `postgres-data`, `redis-data`, `uploads`, and for Caddy
`caddy-data` and `caddy-config`. With the default project name they appear as
`stackweight_postgres-data` and so on in `docker volume ls`.

The API, the workers, the scheduler and the web app run as user 10001 with a read-only root
file system, no Linux capabilities and `no-new-privileges`. PostgreSQL and Redis sit on an
internal network with no route to the internet; the worker and the scheduler are only on that
network.

## Prices

Estimates use the prices of the active price snapshot in PostgreSQL. Two services keep it
current:

- `scheduler` sends a refresh message for every provider with published prices every day at 02:00 UTC
  (`PRICING_REFRESH_CRON` in `.env`, a five-field cron expression in UTC); GCP needs a
  pricing API key. It needs nothing but Redis.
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
      `www.mongodb.com` and `upstash.com`: their pricing pages, a few dozen in all.

The parse worker never joins `egress`, so the service that reads uploaded stacks has no
route to the internet.

AWS and Azure prices are downloaded for every region unless `PRICING_REGIONS` in `.env`
narrows them, and the scheduler queues the first download when it starts. All regions take
about half an hour for AWS and five minutes for Azure, and about 17 GB of PostgreSQL disk for
AWS and 1 GB for Azure per kept download, with room for one more while a refresh runs
(`PRICING_KEEP_SNAPSHOTS`, 3 by default, is how many are kept). The
[Komodo guide](komodo.md#prices) has the measured figures. When prices change, the baselines
of done scans priced with older prices (or none) are evaluated again in the background.

For GCP prices you need a free Cloud Billing API key; the
[Komodo guide](komodo.md#google-cloud-prices) shows how to create one. Either set
`GCP_PRICING_API_KEY` in `.env`, or write the key to `secrets/gcp_pricing_api_key` and
uncomment the `gcp_pricing_api_key` lines in `compose.yaml` (the `GCP_PRICING_API_KEY_FILE`
line and the entries in both secret lists); not both. Without a key, GCP resources stay
unpriced and the scheduler skips GCP.

On a host without internet access the refreshes fail and the last active prices stay in
use. Build a snapshot file on a machine that has access (`stackweight pricing snapshot`) and
import it under Instance administration, Pricing, Import a snapshot file. The pricing worker
imports it; it needs no internet access for that.

## Requirements

- Docker Engine 24 or newer with the Compose plugin (`docker compose version` shows 2.24 or
  newer).
- About 2 GB of free memory and 2 GB of disk for the images.
- `git`, to get the repository.

## Set up

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight/deploy/compose
cp .env.example .env
./generate-secrets.sh
```

`generate-secrets.sh` creates `./secrets` with the PostgreSQL and Redis passwords, the
encryption key and the connection URLs. The folder is readable only by you. Running the
script again keeps the files that exist. Keep a copy of this folder with your backups: the
encryption key protects stored second-factor secrets, and without it they cannot be read.

Edit `.env`. The one setting you must check is `PUBLIC_BASE_URL`, the address people type in
the browser, such as `https://stackweight.home.arpa`. Every line in `.env` is also passed to
the server, so any server setting listed there can be changed in the same file. Do not put
`DATABASE_URL`, `REDIS_URL` or `SECRET_KEY_ENCRYPTION` in `.env`: they come from the secret
files, and the server refuses a setting given both ways.

## Build the images

```sh
docker compose build
```

This builds `stackweight-server` and `stackweight-web` from the repository and tags them
with the names and `STACKWEIGHT_VERSION` from `.env`. Once releases are published you can
use `docker compose pull` instead.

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

**With Caddy (the `tls` profile).** Caddy listens on ports 80 and 443 and sends `/api/*` to
the API and everything else to the web app, so the browser sees one address. Set
`SITE_ADDRESS` in `.env`:

- a public DNS name that points at this machine: Caddy gets a Let's Encrypt certificate.
  Ports 80 and 443 must be reachable from the internet.
- a LAN name or an IP address (`stackweight.home.arpa`, `192.168.1.20`): Caddy issues the
  certificate from its own local authority. Trust its root once on each device; it is in
  the `caddy-data` volume at `/data/caddy/pki/authorities/local/root.crt`.

```sh
docker compose --profile tls up -d
```

**Behind a reverse proxy you already run** (Traefik, nginx, Nginx Proxy Manager, another
Caddy): start without the profile. The web app listens on `127.0.0.1:3000` and the API on
`127.0.0.1:8000`. See [Behind a reverse proxy](reverse-proxy.md).

```sh
docker compose up -d
```

`docker compose ps` shows each service as `healthy` when it is ready. The API also answers
`GET /readyz` with the state of the database and Redis:

```sh
curl http://127.0.0.1:8000/readyz
# {"status":"ok","database":"ok","redis":"ok"}
```

## Create the first administrator

```sh
docker compose exec server stackweight-server create-superadmin --email you@example.com
```

The command asks for the password twice (12 characters or more). The account is an instance
administrator and can sign in through the API at `POST /api/v1/auth/login`.

Sign in to the web app with this account. To try the web app without a server instead,
build its image with `--build-arg STACKWEIGHT_MOCK=1`: it then shows a sample stack, accepts
any email with the password `correct horse battery staple` and calls no API.

## Settings for small machines

| Setting in `.env` | Default | What it does |
|---|---|---|
| `WORKER_MEM_LIMIT` | `2g` | Memory limit of the worker container. |
| `WORKER_PROCESSES` | `2` | Worker processes. Use 1 on a Raspberry Pi. |
| `WORKER_THREADS` | `1` | Threads per worker process. |
| `API_WORKERS` | `1` | API processes. |
| `PRICING_WORKER_MEM_LIMIT` | `1g` | Memory limit of the pricing worker container. |
| `PRICING_WORKER_PROCESSES` | `1` | Pricing worker processes. |
| `PRICING_WORKER_THREADS` | `1` | Threads per pricing worker process. |
| `SCHEDULER_MEM_LIMIT` | `256m` | Memory limit of the scheduler container. |
| `MAX_UPLOAD_BYTES` | `209715200` | Largest upload (200 MiB). |

## Single sign-on and mail

To use OpenID Connect, set `OIDC_ISSUER` and `OIDC_CLIENT_ID` in `.env`, write the client
secret to `secrets/oidc_client_secret`, and uncomment the `oidc_client_secret` lines in
`compose.yaml` (the `OIDC_CLIENT_SECRET_FILE` line and the entries in both secret lists).
Outgoing mail for invitations and password resets works the same way: pick a provider in
`.env` and put its password or key in `secrets/smtp_password` or `secrets/resend_api_key`.
[Email](email.md) has the steps for Gmail, Resend and other SMTP servers.

## Stop and remove

```sh
docker compose --profile tls down        # stops the stack, keeps the data
docker compose --profile tls down -v     # also deletes every volume: all data is gone
```

Next: [backups and upgrades](backups-and-upgrades.md).

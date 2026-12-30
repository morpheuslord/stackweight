# Server configuration

The server, its workers and the scheduler read their configuration from environment
variables when they start. Each setting below is an upper-case variable. Names are not case
sensitive. Unknown variables are ignored, so check the spelling of one that seems to do nothing. An
empty variable counts as unset.

Where to put them:

- **[Docker Compose](../deploy/homelab.md)**: in `deploy/compose/.env`, whose every line reaches the
  server. Passwords and keys go in files under `secrets/`.
- **[Komodo](../deploy/komodo.md)**: in the stack's environment. Only the names that the compose file
  lists reach the containers; [Other settings](../deploy/komodo.md#other-settings) shows how to add one.

Run `docker compose up -d` after a change. A plain restart keeps the old values. When a value is not
valid, the server stops at its start and the last lines of `docker compose logs server` say which
setting and why:

```text
Value error, MAIL_PROVIDER=gmail needs SMTP_USERNAME (the Gmail or Workspace
address) and SMTP_PASSWORD (a 16-character app password)
```

Settings marked **file** can also be read from a file: set `NAME_FILE` to the path instead of
`NAME`, as Docker and Kubernetes secrets are usually mounted. Trailing newlines in the file
are removed. Setting both `NAME` and `NAME_FILE` is an error, so a stale value never wins
without notice.

Lists (`OIDC_SCOPES`, `PRICING_REGIONS`, `METRICS_ALLOWED_CIDRS`) are written as JSON arrays,
for example `PRICING_REGIONS='["us-east-1","eu-west-1"]'`.

## Connections and keys

These four have no default; the server does not start without them.

| Variable | File | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | file | PostgreSQL 16 or newer, as `postgresql://user:password@host:5432/name`. The server picks the asyncpg driver for the API and psycopg for the price tables. |
| `REDIS_URL` | file | Redis 7.2 or newer, as `redis://host:6379/0`. Holds sessions, rate limits, job queues and scan progress events. |
| `SECRET_KEY_ENCRYPTION` | file | One or more Fernet keys, separated by commas. The first encrypts; all of them decrypt, so keys can be rotated by putting the new key first. Generate one with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. |
| `PUBLIC_BASE_URL` | | The address people open in a browser, such as `https://stackweight.example.com`. Used in invitation links and as the single sign-on redirect base. |

## Sessions and sign-in

| Variable | Default | Meaning |
| --- | --- | --- |
| `SESSION_IDLE_HOURS` | `12` | A session ends after this many hours without a request (1 to 720). Remembered sessions are exempt. |
| `SESSION_ABSOLUTE_DAYS` | `7` | A session ends this many days after sign-in, whatever its use (1 to 90). |
| `SESSION_REMEMBER_DAYS` | `30` | A session started with "Keep me signed in" lasts this many days from sign-in (1 to 90), or `SESSION_ABSOLUTE_DAYS` if that is longer, whatever its use. |
| `LOGIN_ATTEMPTS_PER_WINDOW` | `10` | Sign-in attempts allowed per email and address in one window. |
| `LOGIN_WINDOW_SECONDS` | `900` | Length of the sign-in rate limit window, in seconds (at least 60). |
| `MFA_TOKEN_MINUTES` | `5` | How long the second sign-in step stays open after the password was accepted (1 to 30). |

Without "Keep me signed in" (`"remember": true` on `POST /api/v1/auth/login`), the session
and CSRF cookies have no Max-Age or Expires, so the browser drops them when it closes, and
the session also ends after `SESSION_IDLE_HOURS` idle or `SESSION_ABSOLUTE_DAYS`. With it,
both cookies persist for the remembered lifetime and the idle timeout does not apply.
Changing the password, a reset and disabling the account end remembered sessions too.

## Uploads, agent submissions and jobs

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAX_REQUEST_BODY_BYTES` | `10485760` (10 MiB) | Largest body of any other request, such as a scenario or an inline evaluation. Larger bodies get 413. |
| `MAX_UPLOAD_BYTES` | `209715200` (200 MiB) | Largest zip upload. Bytes are counted while the body arrives; the request ends with 413 as soon as it passes the limit and the partial file is deleted. |
| `MAX_AGENT_PAYLOAD_BYTES` | `67108864` (64 MiB) | Largest gzip body an agent may send, as sent. |
| `MAX_AGENT_PAYLOAD_DECOMPRESSED_BYTES` | `536870912` (512 MiB) | Most bytes an agent body may expand to. Checked while decompressing, so a compression bomb stops at this size. |
| `PARSE_TIMEOUT_SECONDS` | `300` | Time limit of one parse job. A parse that runs longer fails the scan. |
| `UPLOAD_DIR` | `/data/uploads` | Where uploaded archives and price snapshot files wait for a worker. The API and the workers must share it. Archives are deleted after parsing unless the project keeps uploads. |
| `EVAL_WORKERS` | `0` | Worker processes (or threads, with `EVAL_PROCESSES=false`) that run interactive evaluations for the API. `0` means one per CPU. |
| `EVAL_PROCESSES` | `true` | Run interactive evaluations in a pool of worker processes, each with its own price cache and database connection. `false` runs them in threads of the API process. |
| `MAX_BENCHMARK_IMPORT_BYTES` | `8388608` (8 MiB) | Largest benchmark result file a project may import (16 MiB at most). Larger files get 413. The whole request also stays under `MAX_REQUEST_BODY_BYTES`. |
| `MAX_DEFINITIONS_BYTES` | `1048576` (1 MiB) | Largest definition set source. Larger sources get 413. |
| `EVALUATION_CACHE_MINUTES` | `60` | How long the result of an unsaved evaluation (a workspace edit, or the load sweep the charts ask for) is kept in Redis, compressed, by its input hash, so asking again answers at once (0 to 10080; `0` keeps nothing). The input hash covers the active price snapshots, so a new price download is never answered from the cache. |
| `EVENTS_RETENTION_HOURS` | `24` | How long the last progress event of a scan is kept in Redis for clients that connect late (1 to 720). |
| `AGENT_SUBMISSIONS_PER_HOUR` | `30` | Scans one agent key may submit per hour. Further submissions get 429 with `Retry-After`. |
| `CHANGES_PER_HOUR` | `120` | New comparisons one caller may start per hour, previews of merges and comparisons of load versions included. Reading a finished one is free. Further ones get 429 with `Retry-After`. |

## Pricing

| Variable | Default | Meaning |
| --- | --- | --- |
| `GCP_PRICING_API_KEY` | none (file) | API key for the Google Cloud Billing Catalog API ([how to create one](../deploy/komodo.md#google-cloud-prices)). GCP prices are not refreshed without it. AWS and Azure need no key. |
| `PRICING_REFRESH_CRON` | `0 2 * * *` | When the scheduler queues a price refresh, as a five-field cron expression in UTC. |
| `PRICING_SCHEDULES` | none | Times of their own for some providers, as a JSON object of five-field cron expressions in UTC, such as `{"azure": "0 5 * * 0", "vercel": "off"}`. `off` pulls only on demand, after the first pull that a new installation makes. The others follow `PRICING_REFRESH_CRON`. The names are `aws`, `azure`, `gcp`, `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas` and `upstash`. |
| `PRICING_REGIONS` | none | Regions to download AWS, Azure and Google Cloud prices for. All regions when unset. The other platforms are small and always read whole. A stack in a region left out shows its prices as Unknown. |
| `PRICING_KEEP_SNAPSHOTS` | `3` | Snapshots kept per provider, the active one included. Older ones are deleted with their rows after each refresh. An all-region AWS snapshot is about 17 GB in PostgreSQL and the Compute Savings Plans rates in it add a few more, Azure about 0.7 GB. |
| `MAX_PRICE_IMPORT_BYTES` | `4294967296` (4 GiB) | Largest snapshot file accepted by `POST /api/v1/pricing/import`. |

AWS, Azure and Google Cloud price lists are read piece by piece: a file for each service and
region on AWS, the pages of a service elsewhere. A piece that breaks off is asked for again
after the others and goes on where it stopped. What still cannot be read keeps the last prices
read, with their age: the Prices page and `GET /api/v1/pricing/library` name each such service,
when its prices were read and what went wrong. A service that never had any prices shows as
Unknown in estimates, never as free. An AWS file whose edition the active prices already hold
is not downloaded again.

A service that has more than 20 percent fewer rows than in the active snapshot is treated the
same way: it keeps its last prices while the other services take their new ones. An
administrator can take the new rows with `force` in the API or `--force` on the command line.
A price read from a published page (Cloudflare, Vercel and the other platforms) that is more
than three times higher or lower than the last one read there is held back as well, since that is
more often a rewritten page than a new price; the Prices page names it, and `force` takes it.
A refresh that brings nothing usable at all is refused, and the active prices stay as they were.

## Single sign-on

Single sign-on is on when `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` are all
set. Setting only some of them is an error. [Single sign-on](../deploy/homelab.md#single-sign-on) has the
steps, the redirect URI to register, and who gets an account.

| Variable | Default | Meaning |
| --- | --- | --- |
| `OIDC_ISSUER` | none | The provider's issuer URL. Its discovery document is read from `/.well-known/openid-configuration` under it. |
| `OIDC_CLIENT_ID` | none | The client id registered with the provider. |
| `OIDC_CLIENT_SECRET` | none (file) | The client secret. |
| `OIDC_SCOPES` | `["openid","email","profile"]` | Scopes requested. Must include `openid`. |
| `OIDC_PROVIDER_NAME` | `oidc` | Name stored with each linked identity (1 to 64 characters). Change it only before anyone has signed in. |

## Outgoing mail

Mail carries invitations, password reset links, alerts and test messages. `MAIL_PROVIDER` picks the
service; [Email](../deploy/email.md) has setup steps for each one. Without mail, invitation
links are returned to the administrator who created the invitation, and people who forget
their password ask an administrator to run `stackweight-server reset-password`.

When `MAIL_PROVIDER` is unset, the server sends through SMTP if `SMTP_HOST` and a sender
are set (as releases before `MAIL_PROVIDER` did) and sends nothing otherwise. The server
refuses to start when the chosen provider is missing a setting it needs, and says which.

| Variable | Default | Meaning |
| --- | --- | --- |
| `MAIL_PROVIDER` | see above | `none`, `smtp`, `gmail` (Google SMTP with an app password) or `resend` (the Resend HTTP API). |
| `MAIL_FROM` | `SMTP_FROM`, or `SMTP_USERNAME` for Gmail | Sender, as `sw@example.com` or `Stackweight <sw@example.com>`. With Resend it must be on a domain verified there. |
| `SMTP_HOST` | none (`smtp.gmail.com` for Gmail) | Mail server host. |
| `SMTP_PORT` | `587`, or `465` with `SMTP_SECURITY=tls` | Mail server port. |
| `SMTP_SECURITY` | `starttls` (from `SMTP_STARTTLS`) | `starttls` upgrades a plain connection, `tls` speaks TLS from the start (port 465), `none` sends in clear text (only for a relay on a trusted network). |
| `SMTP_USERNAME` | none | User name, when the server needs one. For Gmail, the Gmail or Workspace address. |
| `SMTP_PASSWORD` | none (file) | Password, set together with `SMTP_USERNAME`. For Gmail, a 16-character app password. |
| `SMTP_FROM` | none | Older name of `MAIL_FROM`, still read. |
| `SMTP_STARTTLS` | `true` | Older switch: `false` means `SMTP_SECURITY=none` when `SMTP_SECURITY` is unset. |
| `RESEND_API_KEY` | none (file) | Resend API key, needed with `MAIL_PROVIDER=resend`. A sending-only key is enough. |

Each delivery gives up after 15 seconds. Logs record the provider, the recipient's domain
and the outcome, never the address, the message or a credential. Superadmins can send a test
message from `POST /api/v1/admin/mail/test` or with `stackweight-server mail test`.

## Alerts

[Alerts](../getting-started/alerts.md) are set up in each project. The API process sends them, so it needs a way to the
internet; the workers need none.

| Variable | Default | Meaning |
| --- | --- | --- |
| `ALERTS_POLL_SECONDS` | `10` | How often the API looks for messages to send. `0` sends none from this process: use it when only some of several API servers may reach the internet. |

## AI explanations

Optional. Members can ask an AI provider to explain the computed load, cost, bottlenecks and
division in plain words. It is off by default, and each organisation must turn it on too.
Superadmins set it up under **Instance administration**, **AI**; these variables only seed the first default,
used until an administrator saves settings there. See
[AI explanations](../deploy/ai-explanations.md).

| Variable | Default | Meaning |
| --- | --- | --- |
| `AI_PROVIDER` | none | `none`, `openrouter`, `anthropic`, `openai` or `ollama`. Setting it turns explanations on for the instance (organisations still opt in). |
| `AI_MODEL` | none | The model id as the provider names it, for example `llama3.1:8b` for Ollama. |
| `AI_API_KEY` | none (file) | The provider's API key. Not needed for Ollama. Saved settings keep their key sealed with `SECRET_KEY_ENCRYPTION`. |
| `AI_BASE_URL` | `http://ollama:11434` | Ollama's address, `http://` or `https://` only. Ignored for the hosted providers, which are only called on their official hosts. |
| `AI_TIMEOUT_SECONDS` | `45` | How long one call may take (5 to 300). |
| `AI_MAX_OUTPUT_TOKENS` | `900` | The longest reply asked for (64 to 8000). |
| `AI_REQUESTS_PER_HOUR` | `30` | Explanations one person may ask for per hour (1 to 10000). |

Only the API process calls the provider. Logs record the provider, model, token counts and
duration of each call, never the prompt, the reply or the key.

## Instance

| Variable | Default | Meaning |
| --- | --- | --- |
| `SELF_SERVICE_ORGS` | `false` | Let any signed-in user create an organisation. When false, only instance administrators can. |
| `MIGRATE_ON_START` | `true` | Upgrade the database schema when the API starts. Turn it off to run `stackweight-server migrate` yourself. |
| `METRICS_ALLOWED_CIDRS` | `["127.0.0.1/32"]` | Client networks allowed to read `GET /metrics`. Others get 403. In a container, requests from the host come from the Docker network's gateway: see [Metrics](../deploy/homelab.md#metrics). |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. Logs are JSON on standard output; fields named like passwords, secrets, tokens, keys, cookies and authorization headers, and values shaped like agent keys, are replaced before they are written. |

## Processes

All processes read the same variables.

| Process | Command | Needs internet |
| --- | --- | --- |
| API | `uvicorn stackweight_server.main:create_app --factory` | only for single sign-on, outgoing mail and AI explanations |
| Parse and evaluation worker | `dramatiq stackweight_server.jobs.worker --queues default` | no |
| Pricing worker | `dramatiq stackweight_server.jobs.worker --queues pricing` | yes, to the providers' price lists |
| Scheduler | `python -m stackweight_server.jobs.scheduler` | no |

The scheduler only queues messages. Only the pricing worker downloads prices.

In the server image the entry point starts each process by name: `api`, `worker`,
`pricing-worker` and `scheduler`. `migrate` upgrades the database and ends, and anything else is run as a
command. The Compose deployment runs all four; see
[Run Stackweight with Docker Compose](../deploy/homelab.md).

These variables are read by the entry point of the image, not by the server itself:

| Variable | Default | Meaning |
| --- | --- | --- |
| `API_WORKERS` | `1` | API processes. One is enough for [about 25 people at the same time](../benchmarks/speed.md). |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` (the frontend network in Compose, everything in Komodo) | Addresses the API accepts `X-Forwarded-For` and `X-Forwarded-Proto` from, separated by commas. See [Behind a reverse proxy](../deploy/reverse-proxy.md#which-addresses-the-api-trusts). |
| `WORKER_PROCESSES`, `WORKER_THREADS` | `2`, `1` | Size of the worker. |
| `PRICING_WORKER_PROCESSES`, `PRICING_WORKER_THREADS` | `1`, `1` | Size of the pricing worker. |
| `WORKER_QUEUES` | `default` | The queue the worker serves. |

And these are read by Docker Compose from `.env`, to fill in the compose files:

| Variable | Default | Deployment | Meaning |
| --- | --- | --- | --- |
| `STACKWEIGHT_VERSION` | `latest`; a release in Komodo | both | Tag of both images. |
| `STACKWEIGHT_SERVER_IMAGE`, `STACKWEIGHT_WEB_IMAGE` | the images on `ghcr.io` | Compose | Use other images, such as from your own registry. |
| `BIND_ADDRESS`, `WEB_PORT`, `SERVER_PORT` | `127.0.0.1`, `3000`, `8000` | Compose | Where the web app and the API listen on the host. |
| `HTTP_PORT`, `HTTPS_PORT` | `80`, `443`; `8080`, `8443` in Komodo | both | Host ports of Caddy. |
| `SITE_ADDRESS` | `localhost` | Compose | The name or address Caddy serves, which decides how it gets a certificate. |
| `TRUSTED_PROXIES` | `127.0.0.1/32` | Compose | Proxies in front of Caddy, separated by spaces. |
| `FRONTEND_SUBNET` | `172.30.250.0/24` | Compose | Range of the network that Caddy, the web app and the API share. |
| `WORKER_MEM_LIMIT`, `PRICING_WORKER_MEM_LIMIT`, `SCHEDULER_MEM_LIMIT` | `2g`, `1g`, `256m` | Compose | Memory limits. |
| `LAN_HOST` | `localhost` | Komodo | The host's LAN address or name, for the certificate. |
| `POSTGRES_DIR`, `REDIS_DIR`, `UPLOADS_DIR`, `CADDY_DIR` | `./data/...` | Komodo | Host folders for the data. |
| `POSTGRES_19_DIR` | `POSTGRES_DIR` with `-19` added | Komodo | Host folder of PostgreSQL 19, to put it on another disk. |
| `CLOUDFLARE_TUNNEL_TOKEN`, `CLOUDFLARED_VERSION`, `CLOUDFLARED_METRICS_PORT` | none, a pinned version, `20299` | Komodo | The Cloudflare Tunnel. |

## Administration commands

Run them in the `server` container, with `docker compose exec server` in front.

```text
stackweight-server migrate
stackweight-server create-superadmin --email EMAIL
stackweight-server reset-password --email EMAIL [--link]
stackweight-server mail test --to EMAIL
stackweight-server pricing import FILE [--force]
stackweight-server pricing refresh PROVIDER [--force]
stackweight-server openapi export [--out FILE] [--check]
```

`pricing import` loads a snapshot file written by the core package and makes it the
provider's active prices. `pricing refresh` downloads prices in the current process, so run
it where internet access is allowed: in the `pricing-worker` container. `PROVIDER` is `aws`, `azure`,
`gcp`, `cloudflare`, `vercel`, `netlify`, `supabase`, `neon`, `mongodbatlas`, `upstash`, `twingate` or `tailscale`. Both then
queue what a price pull in the web app does: the newest scan of each open branch and the live one are
worked out again with the new prices. `openapi export` prints or writes the API description.
`reset-password` asks for a new password for an account and ends its sessions, or with
`--link` prints a one-time reset link (valid 30 minutes) to pass on, for servers without
mail. `mail test` sends a test message through the configured mail provider and prints the
provider's answer when it fails.

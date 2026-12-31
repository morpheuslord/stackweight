# Komodo and Cloudflare Tunnel

`deploy/komodo/compose.yaml` is a single-file Compose stack for homelabs. It needs no other
file from the repository, so it works with Komodo's UI stacks (paste the compose file and
the environment) as well as with a plain `docker compose up -d`:

```sh
mkdir stackweight && cd stackweight
base=https://raw.githubusercontent.com/morpheuslord/stackweight/main/deploy/komodo
curl -fsSL $base/compose.yaml -o compose.yaml
curl -fsSL $base/.env.example -o .env
# fill in .env (see the table below), then:
docker compose up -d
```

Compared with the [Docker Compose guide](homelab.md) it is deliberately simple:

- passwords and the encryption key come straight from `.env`, with no secret files;
- data lives in host folders (bind mounts) that you choose in `.env`;
- no extra container hardening, one Docker network (the optional cloud scanner has its own);
- the app is open on your LAN, and a `cloudflared` container publishes it through a
  Cloudflare Tunnel without opening ports on your router;
- images come from `ghcr.io/morpheuslord/stackweight-*`, nothing is built.

## Set up the stack in Komodo

1. Create a stack in the Komodo UI and paste `deploy/komodo/compose.yaml` into its compose
   box.
2. Paste `deploy/komodo/.env.example` into the stack's Environment box and fill it in:

    | Setting | Value |
    | --- | --- |
    | `PUBLIC_BASE_URL` | The address people open, such as `https://stackweight.example.com` (your Cloudflare hostname) |
    | `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | `openssl rand -hex 24` for each (letters and digits only) |
    | `SECRET_KEY_ENCRYPTION` | `python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`. Keep a copy with your backups: stored credentials can't be read without it |
    | `LAN_HOST` | The host's LAN IP or LAN name, such as `192.168.1.20` |
    | `HTTP_PORT`, `HTTPS_PORT` | Host ports, `8080` and `8443` by default |
    | `POSTGRES_DIR`, `REDIS_DIR`, `UPLOADS_DIR`, `CADDY_DIR` | Host folders for data, `./data/...` next to the compose file by default. PostgreSQL 19 uses the name in `POSTGRES_DIR` with `-19` added; the folder without it held the data of 1.0.1 and earlier, and stays empty on a new installation |
    | `STACKWEIGHT_VERSION` | Image tag. The file names the release it belongs to |
    | `PRICING_REGIONS` | Optional. Leave it out (or `null`) for every region, the default; a JSON list such as `["ap-south-1"]` narrows the download. See [Prices](#prices) |
    | `GCP_PRICING_API_KEY` | Optional. A free Cloud Billing API key for Google Cloud prices. See [Prices](#prices) |
    | `CLOUDFLARE_TUNNEL_TOKEN` | The tunnel's token (see below). Not using Cloudflare? Delete the `cloudflared` service from the compose file |
    | `MAIL_PROVIDER` and its settings | Optional. `gmail`, `resend` or `smtp` for invitation emails and password resets; leave empty to send no mail. See [Email](email.md) |
    | `AI_PROVIDER` and its settings | Optional, and easier to set in the web app. See [AI explanations](ai-explanations.md) |
    | `COMPOSE_PROFILES`, `SCANNER_KEYS` | Optional. `security-scan` and a scanner key start the container that [reads your running cloud](security-scan.md) for the security map. The sign-in to your cloud is set in the web app |

3. Deploy the stack. Every container (`postgres`, `redis`, `server`, `worker`,
   `pricing-worker`, `scheduler`, `web`, `caddy`, `cloudflared`) stays running and shows as
   healthy once ready. None of them runs once and exits.
4. Wait for the first price download. On its first start the scheduler queues a price
   download for AWS and Azure, every region, and the `pricing-worker` runs it: about half an
   hour for AWS and five minutes for Azure (see [Prices](#prices)). Until it finishes, costs
   show as Unknown, never as $0, and the overview says that prices are still downloading.
   Scans uploaded meanwhile are priced again by themselves once the download finishes. After
   that, prices refresh nightly at 02:00 UTC. **Instance administration**, **Prices** in the web app
   shows each provider's state; the log of `pricing-worker` in Komodo shows progress.
5. Create the first administrator from the `server` container's terminal in Komodo (or
   `docker compose exec server ...`):

    ```sh
    stackweight-server create-superadmin --email you@example.com
    ```

    It asks for a password twice, 12 characters or more. Then open `PUBLIC_BASE_URL`, or
    `https://<LAN_HOST>:8443` on the LAN, and sign in.
    [What to do next](homelab.md#create-the-first-administrator) is the same as in the other deployment.

## Other settings

Only the settings that `compose.yaml` names reach the containers. To use another one from
[Server configuration](../reference/server-configuration.md), add it to the environment and one line
for it under `x-server-environment` in the compose file, such as:

```yaml
x-server-environment: &server-environment
  # ...
  PRICING_REFRESH_CRON: ${PRICING_REFRESH_CRON:-0 2 * * *}
  LOG_LEVEL: ${LOG_LEVEL:-INFO}
```

For [single sign-on](homelab.md#single-sign-on), add these three and set them in the environment. Empty
values count as unset, so the lines can stay when you do not use it:

```yaml
  OIDC_ISSUER: ${OIDC_ISSUER:-}
  OIDC_CLIENT_ID: ${OIDC_CLIENT_ID:-}
  OIDC_CLIENT_SECRET: ${OIDC_CLIENT_SECRET:-}
```

## Prices

Prices come from each provider's public price list and are kept in PostgreSQL. AWS and
Azure need no key and are downloaded for every region unless `PRICING_REGIONS` narrows
them.

What the first download of every region takes, measured for 1.0.0.dev6 (the release's price
snapshot files, a GitHub-hosted runner for the download, a 4-core host with PostgreSQL 16
for the load):

| | AWS | Azure |
| --- | --- | --- |
| Price rows | 8.6 million | 0.9 million |
| Downloaded | about 6.5 GB of CSV (EC2 alone is 6 GB over 108 regions) | the Retail Prices API, page by page |
| Download and parse | 11 minutes | 5 minutes |
| Load into PostgreSQL | 17 minutes | 1 minute |
| PostgreSQL disk | about 17 GB (14 GB of rows, 2.5 GB of indexes) | about 0.7 GB |

So the first AWS download takes about half an hour on a fast connection, longer on a slow
one. A refresh writes the new prices next to the active ones and swaps them at the end, so
it needs room for two copies: plan about 40 GB for the PostgreSQL folder.
`PRICING_KEEP_SNAPSHOTS` (1 in this stack) keeps older downloads to fall back on, each about
the same size again. Narrowing to one region cuts all of this to a few percent: one AWS
region is about 300,000 rows, half a GB, and a minute or two.

When prices change, by the first download, a nightly refresh or an import, the baselines of
done scans that were priced with older prices (or none) are evaluated again in the
background, so the overview and scan list catch up by themselves.

Each unpriced item says why: prices not downloaded yet, still downloading, a region this
server does not download, no price in that region, a usage figure to set, a value only known
after deploy, or a resource type Stackweight does not price yet. The Coverage page lists
them.

### Prices of the other platforms

Cloudflare, Vercel, Netlify, Supabase, Neon, MongoDB Atlas, Upstash, Twingate and Tailscale publish their prices
as web pages. The nightly refresh reads them in under a minute, whatever `PRICING_REGIONS`
says. When a provider moves a price on its page, Stackweight keeps the last value it read
and **Admin > Prices** names the price.

### Google Cloud prices

GCP prices need an API key for the Cloud Billing API, which is free to call. Without one,
GCP resources show their price as Unknown and nothing else changes.

1. In the Google Cloud console, pick or create a project.
2. Under APIs and services, Library, enable **Cloud Billing API**.
3. Under APIs and services, Credentials, choose Create credentials, API key. Restrict the
   key to the Cloud Billing API.
4. Set `GCP_PRICING_API_KEY` in the stack's environment and redeploy. The scheduler
   downloads GCP prices when it starts, then nightly with the others.

## Ports on the LAN

Caddy is the one entry point. It sends `/api/*` to the API and everything else to the web
app, on two host ports that are open on the LAN:

| Port | What it serves |
| --- | --- |
| `HTTP_PORT` (8080) | Plain HTTP. This is what the Cloudflare tunnel connects to |
| `HTTPS_PORT` (8443) | HTTPS for LAN browsers: `https://<LAN_HOST>:8443` |

Sign-in cookies are always marked Secure, so a browser on the LAN has to use the HTTPS port;
over plain HTTP the page loads but signing in doesn't stick. Caddy makes the certificate for
`LAN_HOST` from its own local authority. Accept the browser warning once, or trust the root
certificate on your devices: it is at `<CADDY_DIR>/caddy/pki/authorities/local/root.crt`.

## Cloudflare Tunnel

1. In the Cloudflare dashboard (Zero Trust, Networks, Tunnels), create a tunnel with the
   `cloudflared` connector and copy its token.
2. Add a Public Hostname for the tunnel, such as `stackweight.example.com`, with
   service type `HTTP` and URL `<host LAN IP>:<HTTP_PORT>`, for example
   `http://192.168.1.20:8080`.
3. In the stack's environment, set:

    ```sh
    CLOUDFLARE_TUNNEL_TOKEN=<the token>
    PUBLIC_BASE_URL=https://stackweight.example.com
    ```

4. Redeploy. The `cloudflared` container starts with the stack and shows as healthy once the
   tunnel is connected. The token is required: without it, the stack doesn't start, rather
   than leaving a container that restarts over and over.

`cloudflared` uses the host's network (`network_mode: host`), so it reaches the app through
the host's LAN IP and port exactly as a LAN browser does, rather than through a Docker
service name. Its health check uses a metrics port on the host's loopback,
`127.0.0.1:20299`; set `CLOUDFLARED_METRICS_PORT` if something else uses that port. You can also run
`cloudflared` somewhere else on your LAN instead; point the Public Hostname at the same
`http://<host LAN IP>:<HTTP_PORT>`.

### Let the clouds check a sign-in

You need this only when the server is behind Cloudflare Access and a project
[signs in to its cloud with OpenID Connect](security-scan.md#openid-connect-without-a-stored-key). The cloud then has to read the
server's public keys, and it can't sign in to Access. In Zero Trust, add one more self-hosted application for your hostname with the
path `api/v1/cloud-identity`, and give it a policy with the action **Bypass** for **Everyone**. Everything else stays behind Access.
To check it, open `https://stackweight.example.com/api/v1/cloud-identity/keys` in a private window: it shows JSON, not a sign-in page.

Cloudflare refuses request bodies over the limit of its plan (100 MB on the free one). Upload larger
zips over the LAN address, or [push from a terminal](../getting-started/agent.md), which sends only the
result.

## Data folders and ownership

Docker creates missing folders as root. The containers then take ownership of their own:

| Folder | Owner inside the container |
| --- | --- |
| `POSTGRES_DIR` with `-19` added | `70` (postgres), set by the PostgreSQL image on first start |
| `REDIS_DIR` | `999` (redis), set by the Redis image |
| `UPLOADS_DIR` | `10001` (the Stackweight user). The `server` container starts as root, gives this folder to `10001`, then runs the API as `10001` |
| `CADDY_DIR` | root (Caddy runs as root) |

If you create the folders yourself, or move them to an NFS share that squashes root, give
them those owners first, for example `sudo chown -R 10001:10001 ./data/uploads`.

Back up the database with a dump, the uploads folder and your `.env` (above all
`SECRET_KEY_ENCRYPTION`). [Backups and upgrades](backups-and-upgrades.md#the-komodo-stack) has the
commands.

## Upgrade

Read the [changelog](../project/changelog.md), take a backup, change `STACKWEIGHT_VERSION` and
redeploy. The API runs database migrations when it starts. When the changelog names changes of the
compose file, paste the new one too, with your own edits.

**From 1.0.1 or earlier**, the database moves to PostgreSQL 19, and the stack stops with a message until
you ask for that. Follow [From PostgreSQL 16 to 19](backups-and-upgrades.md#from-postgresql-16-to-19).

After an upgrade the scheduler downloads the prices of what the new version knows more of when it
starts; scans of stacks that use them are priced again once it is done. An upgrade to 1.0.2 also puts
the scans of each project on its branch `main` and compares them with one another in the background.

## Troubleshooting

### The stack does not start

| Message | What to do |
| --- | --- |
| `required variable POSTGRES_PASSWORD is missing a value: required` | Fill in that setting in the environment |
| `required variable CLOUDFLARE_TUNNEL_TOKEN is missing a value: required, or delete the cloudflared service` | Set the tunnel's token, or take the `cloudflared` service out of the compose file |
| `server` restarts, and its log ends with `SECRET_KEY_ENCRYPTION must be Fernet keys` | Make the key with the command in the table above; `openssl rand` output does not work |
| `password authentication failed for user "stackweight"` | `POSTGRES_PASSWORD` was changed after the database was created. Set the old one again |

### A scan stays on "Evaluating the scenario", or says the calculation stopped

The API runs evaluations in `EVAL_WORKERS` worker processes (2 in this compose file; `0`
means one per CPU of the host). When one of them is killed, usually by the kernel because
the host or container ran out of memory, the API starts new ones, tries the evaluation
once more and, if it fails again, answers "The calculation stopped unexpectedly" with a
**Try again** button. The server log names how the process ended:

```text
An evaluation process stopped unexpectedly (process 41 killed by SIGKILL); starting new processes.
```

`killed by SIGKILL` almost always means out of memory. To confirm, on the Docker host:

```bash
docker inspect --format '{{.State.OOMKilled}} {{.State.ExitCode}}' stackweight-server-1
sudo dmesg -T | grep -i -E 'out of memory|oom-kill' | tail
docker stats --no-stream stackweight-server-1 stackweight-postgres-1
```

(`dmesg` shows a worker process killed inside the container even when the container
itself keeps running, so `OOMKilled` can read `false`.)

Each evaluation process uses about 100 MB at rest and up to a few hundred MB while it runs,
with every AWS and Azure region loaded. PostgreSQL needs memory of its own for the price
table. If memory is short, set `EVAL_WORKERS=1` in the stack's Environment box and redeploy, or give
the host more memory. `GET /readyz` reports `"evaluation": "restarted"` when it found the processes
stopped and started new ones.

Before 1.0.0, a single price query on a host with every region loaded could read a whole
region's EC2 prices (about 270,000 rows, close to 3 GB in one process), which is what ran
small hosts out of memory; upgrade if you run an older version.

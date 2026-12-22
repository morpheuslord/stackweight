# Komodo and Cloudflare Tunnel

`deploy/komodo/compose.yaml` is a single-file Compose stack for homelabs. It needs no other
file from the repository, so it works with Komodo's UI stacks (paste the compose file and
the environment) as well as with a plain `docker compose up -d`.

Compared with the [Docker Compose guide](homelab.md) it is deliberately simple:

- passwords and the encryption key come straight from `.env`, with no secret files;
- data lives in host folders (bind mounts) that you choose in `.env`;
- no extra container hardening, one Docker network;
- the app is open on your LAN, and a `cloudflared` container publishes it through a
  Cloudflare Tunnel without opening ports on your router;
- images come from `ghcr.io/morpheuslord/stackweight-*`, nothing is built.

## Set up the stack in Komodo

1. Create a stack in the Komodo UI and paste `deploy/komodo/compose.yaml` into its compose
   box.
2. Paste `deploy/komodo/.env.example` into the stack's Environment box and fill it in:

    | Setting | Value |
    |---|---|
    | `PUBLIC_BASE_URL` | The address people open, such as `https://stackweight.example.com` (your Cloudflare hostname) |
    | `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | `openssl rand -hex 24` for each (letters and digits only) |
    | `SECRET_KEY_ENCRYPTION` | `python3 -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`. Keep a copy with your backups: stored credentials can't be read without it |
    | `LAN_HOST` | The host's LAN IP or LAN name, such as `192.168.1.20` |
    | `HTTP_PORT`, `HTTPS_PORT` | Host ports, `8080` and `8443` by default |
    | `POSTGRES_DIR`, `REDIS_DIR`, `UPLOADS_DIR`, `CADDY_DIR` | Host folders for data, `./data/...` next to the compose file by default |
    | `STACKWEIGHT_VERSION` | Image tag, `1.0.0.dev3` |
    | `PRICING_REGIONS` | Regions to fetch prices for, as a JSON list such as `["ap-south-1"]`, or `null` for every region |
    | `CLOUDFLARE_TUNNEL_TOKEN` | The tunnel's token (see below). Not using Cloudflare? Delete the `cloudflared` service from the compose file |
    | `MAIL_PROVIDER` and its settings | Optional. `gmail`, `resend` or `smtp` for invitation emails and password resets; leave empty to send no mail. See [Email](email.md) |

3. Deploy the stack. Every container (`postgres`, `redis`, `server`, `worker`,
   `pricing-worker`, `scheduler`, `web`, `caddy`, `cloudflared`) stays running and shows as
   healthy once ready. None of them runs once and exits.
4. Wait for the first price download. On its first start the scheduler queues a price
   refresh for AWS and Azure, and the `pricing-worker` downloads them. With
   `PRICING_REGIONS` set to your regions this takes minutes; for every region it can take
   hours. Until it finishes, costs show as Unknown, never as $0. After that, prices refresh
   nightly at 02:00 UTC (`PRICING_REFRESH_CRON`). The worker's log in Komodo shows progress.
5. Create the first administrator from the `server` container's terminal in Komodo (or
   `docker compose exec server ...`):

    ```sh
    stackweight-server create-superadmin --email you@example.com
    ```

## Ports on the LAN

Caddy is the one entry point. It sends `/api/*` to the API and everything else to the web
app, on two host ports that are open on the LAN:

| Port | What it serves |
|---|---|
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
`127.0.0.1:20299`; set `CLOUDFLARED_METRICS_PORT` if something else uses that port. You can also run `cloudflared` somewhere else on your LAN instead; point the
Public Hostname at the same `http://<host LAN IP>:<HTTP_PORT>`.

## Data folders and ownership

Docker creates missing folders as root. The containers then take ownership of their own:

| Folder | Owner inside the container |
|---|---|
| `POSTGRES_DIR` | `70` (postgres), set by the PostgreSQL image on first start |
| `REDIS_DIR` | `999` (redis), set by the Redis image |
| `UPLOADS_DIR` | `10001` (the Stackweight user). The `server` container starts as root, gives this folder to `10001`, then runs the API as `10001` |
| `CADDY_DIR` | root (Caddy runs as root) |

If you create the folders yourself, or move them to an NFS share that squashes root, give
them those owners first, for example `sudo chown -R 10001:10001 ./data/uploads`.

Back up the four folders and your `.env` (above all `SECRET_KEY_ENCRYPTION`). The
[backups and upgrades](backups-and-upgrades.md) page covers database dumps.

## Upgrade

Change `STACKWEIGHT_VERSION` and redeploy. The API runs database migrations when it starts.

# Behind a reverse proxy

Use this when a reverse proxy already handles TLS for your homelab (nginx, Caddy, Traefik,
Nginx Proxy Manager and the like) and Stackweight should be one more site on it. Set up the stack as in
[Run Stackweight with Docker Compose](homelab.md) first.

There are two ways. When your proxy can send two paths to two addresses, follow this page from here.
When it takes one address per site, [let the bundled Caddy do that](#a-proxy-that-takes-one-address-per-site).

Start the stack without the `tls` profile:

```sh
docker compose up -d
```

The web app then listens on `127.0.0.1:3000` and the API on `127.0.0.1:8000`
(`BIND_ADDRESS`, `WEB_PORT` and `SERVER_PORT` in `.env`).

## What the proxy must do

- Send requests whose path starts with `/api/` to the API, and everything else to the web
  app, on the same host name. The browser must see one address, because the session cookie
  is set for that address.
- Pass `Host`, `X-Forwarded-For` and `X-Forwarded-Proto`.
- Serve HTTPS. Session cookies are marked `Secure`, so browsers drop them over plain HTTP
  (except on `localhost`).
- Allow request bodies as large as `MAX_UPLOAD_BYTES` (200 MiB by default) for uploads.
- Do not route `/healthz`, `/readyz` or `/metrics`. They are on the API outside `/api/` and
  are meant for local checks only.

Set `PUBLIC_BASE_URL` in `.env` to the address the proxy serves, such as
`https://stackweight.example.com`, and restart with `docker compose up -d`. To check, ask through the
proxy; the answer comes from the API:

```sh
curl https://stackweight.example.com/api/v1/auth/config
# {"oidc":{"enabled":false},"password_reset":false,"remember_days":30}
```

A page of HTML instead means that `/api/` went to the web app.

## Which addresses the API trusts

The API reads the client address from `X-Forwarded-For` only when the connection comes from
an address in `FORWARDED_ALLOW_IPS`. The default is the compose frontend network
(`FRONTEND_SUBNET`, `172.30.250.0/24`), which covers a proxy on the same host: Docker
forwards connections to `127.0.0.1:8000` from that network's gateway. A header sent by
anyone else is ignored, so sign-in rate limits and the audit log record the real address.

A proxy on **another host** connects with its own address. Set `BIND_ADDRESS=0.0.0.0` so the
ports are reachable, add the proxy's address to `FORWARDED_ALLOW_IPS`, and limit ports 3000
and 8000 to that address in your firewall:

```sh
# .env
BIND_ADDRESS=0.0.0.0
FORWARDED_ALLOW_IPS=172.30.250.0/24,192.168.1.5
```

## nginx

```nginx
server {
    listen 443 ssl;
    server_name stackweight.example.com;
    # ssl_certificate and ssl_certificate_key as for your other sites

    client_max_body_size 200m;

    proxy_set_header Host              $host;
    proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    location /api/ {
        proxy_pass http://127.0.0.1:8000;
    }

    location / {
        proxy_pass http://127.0.0.1:3000;
    }
}
```

## Caddy

```caddy
stackweight.example.com {
	handle /api/* {
		reverse_proxy 127.0.0.1:8000
	}
	handle {
		reverse_proxy 127.0.0.1:3000
	}
}
```

Caddy sets `X-Forwarded-For` and `X-Forwarded-Proto` itself. This is the same routing as
`deploy/compose/Caddyfile`, which the `tls` profile uses.

## A proxy that runs in Docker on the same host

A containerised proxy can join the compose frontend network and reach the services by name
instead of through published ports:

```yaml
# in the proxy's compose file
services:
  proxy:
    networks: [stackweight_frontend]
networks:
  stackweight_frontend:
    external: true
```

Then proxy `/api/` to `http://server:8000` and the rest to `http://web:3000`. Its address is
inside `FRONTEND_SUBNET`, so the API already trusts its forwarded headers. The network is
called `stackweight_frontend` with the default project name.

## A proxy that takes one address per site

The bundled Caddy can split the paths and leave TLS to your proxy. In `.env`:

```sh
PUBLIC_BASE_URL=https://stackweight.example.com
SITE_ADDRESS=:80
HTTP_PORT=8080
HTTPS_PORT=8443
TRUSTED_PROXIES=172.30.250.0/24
```

```sh
docker compose --profile tls up -d
```

Point the site of your proxy at `http://127.0.0.1:8080`, or at the host's address on that port when the
proxy runs on another machine. Caddy publishes its ports on every address of the host, so limit them in
your firewall.

`TRUSTED_PROXIES` names the addresses whose `X-Forwarded-For` Caddy believes. A proxy on the same host
arrives from the gateway of the frontend network, so give that network. With the default, sign-in
limits and the audit log show the gateway's address for everybody. For a proxy on another host, give its
address, such as `192.168.1.5/32`.

## When something does not work

| What you see | What to do |
| --- | --- |
| Signing in brings you back to the sign-in page | The browser reached the proxy over plain HTTP; the cookies are `Secure` |
| Uploads stop with 413 | The proxy's own limit on the request body is smaller than the zip (`client_max_body_size` in nginx) |
| Everybody shares one sign-in limit, or the audit log shows one address for all | The API does not trust the proxy: see [Which addresses the API trusts](#which-addresses-the-api-trusts) |
| Links in mail point to another address | `PUBLIC_BASE_URL` is not the address of the proxy |

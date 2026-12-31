# HTTP API

The server's API lives under `/api/v1`. Bodies are JSON except zip uploads, agent
submissions and price snapshot imports. The full description, with every request and
response schema, is the OpenAPI document:

- served by a running server at `/api/v1/openapi.json`, with an interactive view at
  `/api/v1/docs`;
- checked into the repository as `apps/web/lib/api/openapi.json`. CI fails when it does not
  match the server code; regenerate it with
  `uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json`.

Paths on this page leave out `/api/v1`.

## Try it with curl

Most scripts should use an agent key, which a maintainer makes in the project's settings under **Agent
keys**. With the scopes `scan.submit` and `results.read` it can send a stack and read what came of it:

```sh
API=https://stackweight.example.com/api/v1
KEY=swk_...
PROJECT=$(curl -sS -H "Authorization: Bearer $KEY" $API/agent/whoami | jq -r .project_id)

stackweight parse ./infra --out stack.json
jq -n --slurpfile s stack.json '{format: 2, message: "From the pipeline", stack: $s[0]}' \
  | gzip > push.json.gz
curl -sS -H "Authorization: Bearer $KEY" -H 'Content-Type: application/gzip' \
  --data-binary @push.json.gz $API/projects/$PROJECT/scans/agent
```

The answer is the new scan, as it stands before it is worked out:

```json
{
  "id": "01a2ae0e-f124-7e10-aedd-0d84fca624d6",
  "number": 6,
  "display_name": "Scan #6",
  "source": "agent",
  "status": "evaluating",
  "short_id": "e720588",
  "message": "From the pipeline",
  "branch": "main",
  "web_url": "https://stackweight.example.com/home-lab/p/photo-shop/scans/01a2ae0e-f124-7e10-aedd-0d84fca624d6",
  "total_usd": null,
  "holds_users": null,
  ...
}
```

Ask for it again until `status` is `done` or `failed` (then `error` says why):

```sh
curl -sS -H "Authorization: Bearer $KEY" $API/scans/01a2ae0e-f124-7e10-aedd-0d84fca624d6 \
  | jq '{status, total_usd, holds_users}'
```

```json
{
  "status": "done",
  "total_usd": "10126.61793309800121843510000",
  "holds_users": 595862.0689655172
}
```

`holds_users` is how many users the system can carry before its first limit is full. Money is decimal
text, so that nothing is lost on the way; round it when you show it. The examples on this page use the
photo shop of [Several deployments, one system](../getting-started/deployments.md) with its made-up
prices. The [agent](../getting-started/agent.md) does all this with one command.

What an agent key may not do, such as saving load definitions, needs a person's session. It is kept in a
cookie file, and every request that changes something repeats the CSRF token:

```sh
curl -sS -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"email": "you@example.com", "password": "..."}' $API/auth/login
CSRF=$(awk '$6 == "sw_csrf" {print $7}' cookies.txt)

curl -sS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"name": "Home lab", "slug": "home-lab"}' $API/orgs
```

## Authentication

| Caller | How | Notes |
| --- | --- | --- |
| A person | The `sw_session` cookie set by `POST /api/v1/auth/login` (or single sign-on) | Requests other than `GET`, `HEAD` and `OPTIONS` must send the `X-CSRF-Token` header with the value of the `sw_csrf` cookie. |
| The scan agent | `Authorization: Bearer swk_...` | An agent key works on its own project only: `GET /api/v1/agent/whoami`, submitting scans, and what its scopes allow (`results.read` reads scans and results, `scans.manage` renames and deletes scans, `history.write` starts, merges and tags branches). |
| A person's machine | `Authorization: Bearer swk_...` | A personal key, handed out by [signing in with a code](#signing-in-with-a-code). It works on every project its person may use, and does what both its scopes and the person's role allow. |

## Errors

Every error is an RFC 9457 problem document with media type `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Not found",
  "status": 404,
  "detail": "The scan does not exist or you cannot see it.",
  "instance": "/api/v1/scans/01a2ae0e-f124-7e10-aedd-0d84fca624d6",
  "code": "optional_machine_readable_code"
}
```

| Status | Meaning |
| --- | --- |
| 400 | The body could not be read (bad multipart or gzip data). |
| 401 | Not signed in, or the credentials are not valid. |
| 403 | You can see the object but your role does not allow the action. |
| 404 | The object does not exist, or you cannot see it. The API never says which. |
| 409 | Conflict, such as a stale scenario version (the body has `current`) or a push that does not follow the newest scan (`code` is `not_latest`). |
| 410 | A sign-in code is too old or was used. |
| 413 | The body passed a size limit. Uploads, agent submissions and snapshot imports have their own limits; every other body is limited by `MAX_REQUEST_BODY_BYTES`. |
| 415 | The body is not in a format the endpoint reads. |
| 422 | The request is not valid; `errors` lists each problem with its location. |
| 428 | `If-Match` is missing. |
| 429 | Rate limited; `Retry-After` says when to try again. |
| 502 | An outside service the request needs, the AI provider, refused or could not be reached. |
| 503 | A part of the server is not ready. Try again. |

Responses never contain stack traces or file contents.

## Endpoints

[Access control](../rbac.md) says which role has which permission.

### Sign-in

| Method and path | Who | Purpose |
| --- | --- | --- |
| `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` | anyone / session | Sign in, sign out, the signed-in user. Login takes `{"email", "password", "remember"}`; `remember: true` ("Keep me signed in") sets persistent cookies for `SESSION_REMEMBER_DAYS`, otherwise the cookies end with the browser |
| `POST /auth/password` | session | Change the password; ends other sessions |
| `GET /auth/config` | anyone | What the sign-in page may offer: `{"oidc": {"enabled"}, "password_reset", "remember_days"}`. `password_reset` is true when a mail provider is configured; `remember_days` is how long "Keep me signed in" lasts |
| `POST /auth/password-reset/request` | anyone | `{"email"}`. Always 202 with the same `{"detail"}`, whether or not the address has an account. An enabled account that signs in with a password gets a link to `/reset-password?token=...`, valid once for 30 minutes; a newer request replaces older links |
| `POST /auth/password-reset/check` | anyone | `{"token"}`: 204 while the link works, 400 with `code` `reset_token_invalid` otherwise |
| `POST /auth/password-reset/confirm` | anyone | `{"token", "new_password"}` (12 to 1024 characters): 204, the link is used up and every session of the account ends; nobody is signed in. A second factor stays on. 400 `reset_token_invalid` for an unknown, used, replaced or expired link |
| `POST /auth/mfa/totp/setup`, `POST /auth/mfa/totp/confirm`, `DELETE /auth/mfa/totp` | session | Set up or turn off the authenticator app |
| `POST /auth/mfa/totp/verify` | sign-in challenge | Second sign-in step. Keeps the `remember` choice of the password step unless the body sets `remember` |
| `GET /auth/oidc/login`, `GET /auth/oidc/callback` | anyone | Single sign-on; `GET /auth/oidc/login?remember=true` keeps the session signed in |
| `POST /auth/device`, `POST /auth/device/token` | anyone | A machine starts signing in with a code, and asks whether it was approved |
| `POST /auth/device/lookup`, `POST /auth/device/decide` | session | See what a code asks for, and approve or refuse it |
| `GET /auth/agent-keys`, `DELETE /auth/agent-keys/{key_id}` | session / the key itself | Your personal keys. A personal key may revoke itself, which is how a machine signs out |

Reset requests are limited to 10 per client address and 5 per email address in each
`LOGIN_WINDOW_SECONDS` window, and link checks and uses to 20 per client address; past that
the answer is 429 with `Retry-After`. The audit log records `password_reset.requested` for
accounts that got a link and `password_reset.completed` for each reset, with no
organisation. Without mail, an administrator runs `stackweight-server reset-password`.

#### Signing in with a code

A machine without a browser gets a personal key in three steps. It has the shape of
[RFC 8628](https://www.rfc-editor.org/rfc/rfc8628).

1. The machine sends `{"client_name": "laptop"}` to `POST /auth/device` and gets two codes. With
   `"allow_changes": true` it also asks for the scope `project.settings`:

    ```json
    {
     "device_code": "-eIjqqf_jseZJqeaD7Wtlg4NK2YM5W9j10huQX6TuWg",
     "user_code": "HFML-DBLW",
     "verify_url": "https://sw.test/activate",
     "interval": 5,
     "expires_in": 600
    }
    ```

    It shows `user_code` and `verify_url` to the person and keeps `device_code` to itself.
2. The person opens `verify_url`, where they are signed in, and types the short code. The page
   asks `POST /auth/device/lookup` with `{"user_code"}` for the machine's name, its address,
   `needs_totp`, `asks_changes` and `may_change` (the person's role allows it on some project), and
   sends the answer to `POST /auth/device/decide`:
   `{"user_code", "approve", "totp_code"?, "expires_in_days"?, "allow_changes"?}`. Somebody with an
   authenticator app has to give its current code to approve (403 `totp_required` or
   `totp_invalid`). `allow_changes` gives the scope `project.settings`; it answers 422
   `changes_not_asked` when the machine didn't ask, and 403 `changes_not_allowed` when the
   person's role doesn't allow it.
3. Meanwhile the machine sends `{"device_code"}` to `POST /auth/device/token` every `interval`
   seconds. While nobody has decided it gets 202 with `{"status": "pending", "interval": 5}`. After a
   yes it gets 200 with `key`, `key_id`, `expires_at`, `scopes`, `user` and `projects`, once. After a
   no it gets 403 `device_refused`, and 410 `device_code_ended` when the codes are older than ten
   minutes or were used.

An address may start 20 sign-ins in ten minutes, a code may be asked about 20 times a minute, and a
person may try 20 short codes in ten minutes; then the answer is 429.

### Organisations, teams and projects

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET,POST /orgs` | session | List and create organisations |
| `GET,PATCH,DELETE /orgs/{org_id}` | `org.read` / `org.settings.update` / `org.delete` | One organisation; `GET` includes `my_permissions` |
| `GET,POST /orgs/{org_id}/members`, `PATCH,DELETE /orgs/{org_id}/members/{user_id}` | `org.read` / `org.members.manage` | Members and roles |
| `GET,POST /orgs/{org_id}/invites`, `DELETE /orgs/{org_id}/invites/{invite_id}`, `POST /invites/{token}/accept` | `org.members.manage` / invitee | Invitations |
| `POST /orgs/{org_id}/invites/{invite_id}/resend` | `org.members.manage` | Replace a pending invitation's link with a new one valid 7 days (expired ones too, whose `expires_at` has passed) and email it; the answer has `link` only when no email was sent |
| `GET /orgs/{org_id}/audit` | `org.audit.read` | Audit log, newest first. Filters: `actor_id`, `action`, `action_prefix` (such as `invite.`), `target_type`, `target_id`, `after`, `before`, `limit` (1 to 500). For the next page pass the last event's `at` as `before` and its `id` as `before_id`. Each event names its user actor in `actor_email` and `actor_name` |
| `GET /orgs/{org_id}/audit/actions` | `org.audit.read` | Every action name in the organisation's log, for a filter menu |
| `GET,POST /orgs/{org_id}/teams`, `PATCH,DELETE /teams/{team_id}`, `PUT,DELETE /teams/{team_id}/members/{user_id}` | `org.read` / `org.teams.manage` | Teams |
| `GET,POST /orgs/{org_id}/projects` | `org.read` / `project.create` | Projects the caller can read, each in the same shape as `GET /projects/{project_id}`: `settings`, `my_role`, `my_permissions` and `baseline` (the latest baseline evaluation summary or `null`) |
| `GET,PATCH,DELETE /projects/{project_id}` | `project.read` / `project.settings.update` / `project.delete` | One project; includes `my_role`, `my_permissions`, `baseline`, `created_by` and `mine`; `PATCH` takes `name` and `settings` (including `default_regions` and `display_currency`, `USD` only); `DELETE` removes the scans, scenarios, definitions, grants, agent keys and kept uploads |
| `GET,PUT /projects/{project_id}/grants`, `DELETE /projects/{project_id}/grants/{grant_id}` | `project.read` / `project.access.manage` | Access grants; `PUT` replaces the whole list |
| `GET,POST /projects/{project_id}/agent-keys`, `DELETE .../agent-keys/{key_id}` | `agentkey.manage` | Agent keys with their `scopes` (`scan.submit`, `results.read`, `scans.manage`, `history.write`, `security.scan`); the secret is returned once, on creation. The list also has the personal keys that sent scans to the project or may change it (`personal: true`), which only their person can revoke |
| `DELETE /projects/{project_id}/agent-keys/{key_id}/changes` | `agentkey.manage` | Take `project.settings` from a person's key that may change this project. It counts for all their projects; the key goes on working otherwise |
| `GET /agent/whoami` | agent key | The key's project (or, for a personal key, its `user`), scopes and expiry |
| `GET,POST /agent/projects` | any key or session / a personal key or session | The projects the caller may work on, each with `org`, `role`, `can_push` and `head` (the short id of the newest scan on `main`). `POST {name, slug?, org_id?}` creates one where the person may: 403 `project_create_not_allowed`, or 422 `org_required` with `orgs` to choose from |

`my_role` is the caller's effective project role: `maintainer` for organisation owners and
admins, otherwise the highest role a direct or team grant gives them, or `null` when no role
reaches them. Grants count only while the user is a member of the organisation.
`my_permissions` lists every project permission the caller holds. The list computes both for
all projects with a fixed number of queries, so a client needs no request per project.

`PATCH /projects/{project_id}` with `{"settings": {...}}` changes only the keys it lists:
`retain_uploads` (keep uploaded archives after parsing), `accept_agent_code` (let a push carry
the code it was read from, off by default), `apply_free_allowances` (take the
providers' always-free monthly allowances off estimates, on by default), `discounts`
(percent per provider, for example `{"aws": "8"}`; the map is replaced whole, so `{}`
clears it), `credits` (dollars a month per provider, for example `{"aws": "100"}`, replaced
whole too), `month_hours` (1 to 744, 730 by default), `estimate_month` (1 to 120: which month of the
stack's life is priced, so how far stored data has grown), `viewers` (where the users are, as shares
per edge geography that add up to 1), `default_regions` (per provider, the region of resources whose
code names none), `default_definition_set_id` (the load definition in use) and `commitments`
(up to 20 of
`{provider, kind, coverage_percent, term_years, payment, discount_percent, used_percent}`, with
`kind` `savings_plan` or `reserved`, `term_years` 1 or 3 and `payment` `no_upfront`,
`partial_upfront` or `all_upfront`; `discount_percent` is optional and says what the
commitment saves when the price list does not hold its rate; `used_percent`, 100 by default and
above 0, says how much of it is used, because the rest is paid too). Percentages run from 0 to 100;
anything else, or an unknown key, answers 422. `cloud_security` is about
[reading the running cloud](../deploy/security-scan.md): `enabled` (off by default), `depth` (`map` or `full`), `schedule` (`off`,
`daily` or `weekly`) and `regions`; it is replaced whole.

A project's `baseline` comes from the newest scan with a stored baseline evaluation, and that
scenario's most recent evaluation: `scan_id`, `evaluated_at`, `monthly_usd`,
`range_low_usd`, `range_high_usd`, `hidden_usd` (money as decimal text), `coverage_score`,
`unpriced`, `assumed`, `top_bottleneck` (`{address, dimension, util_peak, saturation_scale}`,
where `util_peak` is a fraction of capacity and `null` when unbounded, and `saturation_scale`
is the driver scale at which it fills, when known), `hidden_items` and `hidden_count`.
`hidden_items` lists the six largest hidden-cost rules that fired, each as
`{rule_id, title, monthly_usd, partial, resources}`: `monthly_usd` sums the rule's priced
line items and is `null` (unknown, never zero) when none is priced, `partial` is true when
only some are, and rules with an unknown amount come last. `hidden_count` counts every rule
that fired. The list reads these figures for every project in one query.

### Scans

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `POST /projects/{project_id}/scans/upload` | `scan.create` | Upload a zip archive; answers 202 with the queued scan. `branch`, `message`, `parent` and `new_history` say where it goes, `environment` what its code is read for |
| `POST /projects/{project_id}/scans/environments` | `scan.create` | The environments a zip archive can be read for: `[{name, files}]`, production first. The body is the same as for an upload. Nothing of it is kept |
| `GET /scans/{scan_id}/environments` | `scan.read` | `environment`, the one the scan was read for (or `null`), and `environments`: for each one and each deployment its `files`, its `status` (`picked`, `default` when the code uses it by itself, `unused`) and in `sets` the counts and scaling settings its values would change |
| `POST /projects/{project_id}/scans/agent` | agent key with `scan.submit` | Push a version, as a gzip bundle or a gzip `ParsedStack`; answers 202 with the scan and its `web_url` |
| `POST /projects/{project_id}/scans/preview` | `scan.read` | What a push would cost and hold, without saving it. The body is the same gzip bundle; its `stack`, `load_yaml`, `branch` and `parent` are used. Answers `before` (the scan it would follow, or `null`) and `after`, each with the total, the users it holds, what has no price, each deployment and what crosses from one cloud to another. `?change=true` adds `change`, [why they differ](comparison.md). Counts towards the hourly limit on comparisons |
| `GET /scans/{scan_id}/content` | `scan.read` | What a scan holds: its `stack` and the `load_yaml` it was worked out with. `stackweight pull` uses it. There is no code in it |
| `GET /projects/{project_id}/scans` | `scan.read` | The project's scans, newest first; each carries `summary` from its latest baseline evaluation (`evaluated_at`, `monthly_usd`, `coverage_score`, `top_bottleneck`), or `null` before one exists |
| `GET,PATCH,DELETE /scans/{scan_id}` | `scan.read` / `scan.update` / `scan.delete` | One scan. Each scan has `number` (its number in the project, never reused), `name`, `display_name` (the name or `Scan #N`) and `parent_scan_id` (the scan it was edited from). `GET` also returns `web_url`, the scan's page in the web app. `PATCH` takes `{name}` (`null` or blank removes it). `DELETE` also removes the kept upload; the user who uploaded a scan may delete it while holding `scan.create`. Renames and deletes are audited |
| `GET /scans/{scan_id}/files` | `scan.create` | The files of an uploaded scan that the parser reads, from its kept archive: `available`, `unavailable_reason` (`agent` or `not_kept`), `keeps_uploads`, `editable_limit_bytes` and `files` (`path`, `size`, `editable`) |
| `GET /scans/{scan_id}/files/content?path=` | `scan.create` | One editable file as text; 404 for no such file, 422 for an unsafe path or a file too large or not UTF-8 |
| `POST /scans/{scan_id}/revisions` | `scan.create` | Save edited files as a new scan: `{changes: [{path, content}], deleted: [path], name, environment}`. `environment` reads the same files for another one (`""` for none; the scan's own when left out), and is enough without any edit. Answers 202 with the new queued scan, whose `parent_scan_id` is this scan; it is parsed and evaluated like an upload. 409 when the scan's files are not kept or it came from the agent, 413 past the upload limit, 422 for an unsafe path, a file type the parsers do not read, a file over 1 MiB, or no change. Audited as `scan.revised` |
| `GET /scans/{scan_id}/events` | `scan.read` | Progress as server-sent events |
| `GET /scans/{scan_id}/graph` | `scan.read` | Resources, edges, containment groups and security group hulls for the diagram, with the services the load definitions name (`definition_set_version_id`, or the project's definitions) |
| `GET /scans/{scan_id}/access` | `scan.read` | Who can reach each resource, what each role may do through its policies, and the findings worth a look; takes `definition_set_version_id` too |
| `GET /scans/{scan_id}/unknowns` | `scan.read` | Values the parser could not resolve, and its warnings |

**The running cloud.** All of this answers 409 with the code `security_map_off` until `cloud_security` is on for the project.
[Read your running cloud from the server](../deploy/security-scan.md) is the guide.

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /projects/{project_id}/security` | `scan.read` | Works also while it is off: the `settings`, `scanner_connected` and `scanner_seen_at`, the newest `scan` with its `status` (`waiting`, `running`, `done`, `failed`, `cancelled`), `step`, `done` in percent (or `null`) and `error`, and the `reading` that the map shows. Takes `environment`; `reading.environment` is empty when it is the general one, and the `environment` of the answer is what a scan has to be asked for |
| `GET,POST /projects/{project_id}/security/scans` | `scan.read` / `scan.create`, or an agent key with `scan.submit` | The 20 newest scans. `POST` asks for one, of the `environment` in the query or the general one, and answers 202 at once; 409 with `no_scanner`, `scan_active`, or `no_cloud` when nothing in the code is in a cloud |
| `POST /projects/{project_id}/security/scans/{cloud_scan_id}/cancel` | `scan.create`, or an agent key with `scan.submit` | Cancel a scan. One that is over stays as it is |
| `GET /scans/{scan_id}/security` | `scan.read` | The security map: the reading over the code of this scan, of the environment that the code was read for when there is one. 404 with `no_reading` before there is one |
| `PUT,DELETE /projects/{project_id}/live-cloud` | agent key with `scan.submit` / `project.settings.update` | Send a reading, as gzip JSON; `stackweight security --push` does, and with an `environment` in the query it is kept for that one. Or delete all of them, and cancel the scans |
| `GET,PUT /projects/{project_id}/cloud-sign-ins`, `DELETE .../cloud-sign-ins/{cloud}` | `project.settings.update`, signed in as a person | How scans sign in to `aws`, `azure` and `gcp`, for the `environment` in the query or every other one. `PUT` takes `details` with a `kind` (`aws_role`, `azure_app`, `google_identity` for OpenID Connect; `aws_key`, `azure_secret`, `google_key_file` for a key) and, for a key, its `secret`, which no answer has. `GET` also has the `issuer`, the `subject`, the `commands` for each cloud, and `oidc_problem` when no cloud can reach the server. 422 with `key_required`, `not_a_key`, `not_a_key_file`, `no_key_wanted` or `issuer_not_public`. Works also while the map is off |
| `POST /scanner/claim`, `POST /scanner/scans/{cloud_scan_id}/sign-in`, `POST .../progress`, `PUT .../result`, `POST .../failed` | agent key with `security.scan` | For the scanner: take the next scan of its `environment` (204 when there is none) with `sign_ins=true` in the query when it can use those of the server, get the sign-ins of a scan it runs, say how it goes (`go_on` is false once it is cancelled), send the result or the reason. Each may be repeated |
| `GET /cloud-identity/.well-known/openid-configuration`, `GET /cloud-identity/keys` | anybody | What a cloud reads to check a token of this server. 404 when `PUBLIC_BASE_URL` is an address that no cloud can reach |

**Uploads.** Send the archive as the body with `Content-Type: application/zip`, or as the
field `file` of a `multipart/form-data` body. The size is counted while the body arrives
(`MAX_UPLOAD_BYTES`, 413 when passed) and the first bytes must be a zip header (415
otherwise). The archive is parsed by a worker, which extracts only files the parsers read
and deletes the archive afterwards unless the project keeps uploads.

An upload becomes the next scan of `main`. Query parameters or form fields change that: `branch`
(a branch that exists), `message` (up to 500 characters), `parent` (the scan it follows, see
`not_latest` below), `new_history=true` (start `branch` anew, with nothing before it) and
`environment` (such as `prod`: its value files, overlays and parameters are used). A scan for an
environment that the code does not have fails and names those there are.

```sh
curl -sS -b cookies.txt -H "X-CSRF-Token: $CSRF" \
  -F file=@shop.zip -F branch=third-server -F 'message=A third API server' \
  $API/projects/$PROJECT/scans/upload
```

**What every scan has.** Besides its number a scan has `short_id` (the first 7 characters of a hash
of its content, `null` until it is read), `message`, `branch`, `parents` (scan ids: none for a first
scan, two for a merge), `tags`, `live`, `author` (`{name, kind}`, where `kind` is `user` or
`agent`), `deployments`, `total_usd` and `holds_users` as they were worked out for that version, and
`counts` (`added`, `changed` and `removed` against the scan before, `null` until compared, and
`resources`). `source` is `upload`, `agent`, `merge` or `restore`.

**Agent submissions.** A push is one JSON document compressed with gzip:

```json
{
  "format": 2,
  "branch": "main",
  "parent": "ca098dc",
  "new_history": false,
  "message": "Bigger API server",
  "load_yaml": null,
  "stack": {"schema_version": "1.1"},
  "files": null
}
```

`stack` is the whole [`ParsedStack`](parsed-stack.md), with every deployment of the system in it.
Everything else may be left out. A push is stored whole or not at all.

- `parent` is the newest scan the sender knows. When the branch has a newer one the answer is 409:

    ```json
    {
     "title": "Conflict",
     "status": 409,
     "detail": "main has a newer scan, #2. Get it first, then push again.",
     "code": "not_latest",
     "head": "18dde75",
     "head_number": 2
    }
    ```

- The same bytes sent twice make one scan, so a push whose answer got lost can be sent again.
- `load_yaml` is the load definition kept next to the code. When it differs from the one in use it
  becomes a new version, for the project when pushed on `main`, else for the branch until that is
  merged. One that does not compile refuses the push with 422 `invalid_definitions`. A personal key
  needs a person with `definitions.write` for this.
- `files` is the code, as `{path: text}`. It is refused with 403 `code_not_accepted` unless a
  maintainer turned `accept_agent_code` on for the project. The files are stored like a kept upload:
  the web app can show and edit them, and comparisons show the lines people wrote. Unsafe paths
  give 422 and more than `MAX_UPLOAD_BYTES` gives 413.

A plain `ParsedStack` as the body still works: it is a push to `main` with only a stack. Both the
compressed size and the decompressed size are limited while reading. The document must match the
published schema exactly (unknown fields give 422) and have `schema_version` `1.0` or `1.1`. Resource
types the catalog does not know are kept for the diagram, listed as `unknown_type` warnings and
never priced. Each key may submit `AGENT_SUBMISSIONS_PER_HOUR` scans per hour.

**Progress events.** `GET /scans/{scan_id}/events` answers `text/event-stream`. The first
event is the last one stored for the scan, so a client that connects late still sees where
the scan is; the stream ends after `done` or `failed`. Each event's data is JSON:

```json
{"stage": "parsing", "message": "Parsing", "progress": null, "at": "2026-12-20T10:00:00Z"}
```

Stages, in order: `queued`, `extracting`, `parsing`, `building_graph`, `evaluating`, then
`done` or `failed`.

While the baseline is `evaluating`, events come every quarter second or so and also carry
the engine's step, its counts, the fraction of the evaluation done (`progress`) and the
seconds left once they can be estimated:

```json
{"stage": "evaluating", "message": "Load sweep: point 7 of 20", "progress": 0.35,
 "step": "sweep", "done": 6, "total": 20, "eta_seconds": 12.3, "at": "2026-12-23T10:00:00Z"}
```

`step` is `scenario`, `load`, `saturation`, `pricing` or `sweep`; `done` and `total` are
`null` for steps that have one part. `eta_seconds` is `null` until there is enough to go on.

### History, branches and comparisons

A project's scans are versions of one system. `ref` below is any name for a version: a scan's id,
its number (`14`), its short id, a tag, or a branch, which means its newest scan.

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /projects/{project_id}/history` | `scan.read` | Versions and what happened between them, newest first. Takes `branch`, `events` (true by default), `limit` (1 to 200) and `cursor` (the `next` of the page before) |
| `GET /projects/{project_id}/history/chart?metric=price\|load` | `scan.read` | One point per version and event, oldest first, with `parents` to draw the branches; `needs` is the users the load definition asks for |
| `GET /projects/{project_id}/changes?from=REF&to=REF` | `scan.read` | What differs and why the price moved. `same_inputs=true` prices both sides with today's prices and load, so only edits are left |
| `GET /projects/{project_id}/changes/{job}/events` | `scan.read` | Progress of a comparison as server-sent events |
| `GET /projects/{project_id}/changes/code?from=REF&to=REF` | `scan.read` | The changed lines, with what each edit costs |
| `GET /projects/{project_id}/changes/diagram?from=REF&to=REF` | `scan.read` | Both versions on one diagram, each resource and edge with its `status`. `traffic` says how many operations a second go from one part to another at the peak, before and after |
| `GET /projects/{project_id}/resources/history?address=` | `scan.read` | What each version on `branch` did to one resource, oldest first. What moved its price in between is listed too, with its own `kind` (`prices`, `load`, `update`, `settings`) and no `number` |
| `GET,POST /projects/{project_id}/branches` | `scan.read` / `history.write` | Branches with `ahead`, `behind` and `delta_usd` against `main`; `POST {name, from: REF}` starts one |
| `PATCH,DELETE /branches/{branch_id}` | `history.write` | Rename, close or open (`{name?, state?}`); delete |
| `POST /projects/{project_id}/merges` | `history.write` | `{from, into?, message?, choices?, dry_run?}` |
| `GET /projects/{project_id}/tags`, `PUT,DELETE .../tags/{name}` | `scan.read` / `history.write` | Names for versions; `PUT {scan: REF}` sets or moves one. The tag `live` needs `project.settings.update` |
| `POST /projects/{project_id}/restores` | `history.write` | `{scan: REF, branch?, message?}`: a new scan with the content of an earlier one. Nothing is deleted |

**History rows.** `kind` is `scan` for a version. Other rows are events in which no code changed: a
`load` definition was saved, a `prices` pull or a Stackweight `update` moved the total of the newest
scan, or the `settings` of the deployments did. A scan's row has `headline` (what the code did),
`delta_usd` against the row before it on its line, so the rows add up and an event is never counted
twice, or against the scan before with `events=false`, and `comparison`: `none` for a first scan, `working`, `ready` or `failed`.

```json
{
 "kind": "scan",
 "delta_usd": "7.3000000000000000",
 "headline": "api +$7.30",
 "total_usd": "14.6000000000000000",
 "comparison": "ready"
}
```

The answer of `GET /projects/{project_id}/history` is `{branches, rows, next}`. `branches` are as in
`GET /projects/{project_id}/branches`, `scan` in a row is the whole scan, and `next` is `null` on the last
page. The chart has less, for drawing:

```json
{
  "metric": "load",
  "points": [
    {
      "ref": "01a2ae0c-59b5-753d-a600-f8495833c689",
      "number": 1,
      "kind": "scan",
      "at": "2026-12-25T16:32:54.696058Z",
      "branch": "main",
      "parents": [],
      "value": 397241.3793103448
    },
    ...
  ],
  "needs": 200000.0
}
```

A version keeps the price of its time. After a price pull, an upgrade, or a change to the load
definition or the settings, the newest scan of each open branch and the live scan are evaluated
again. When the total of one moved, that is an event.

**Comparisons.** The newest scan is compared with the one before as soon as both are evaluated. Any
other pair is worked out by a worker when first asked for: the answer is 202 with
`{"job", "progress"}`, and the same request answers 200 once it is done. A finished comparison is
kept for good and has an `ETag`. A client can follow the `job` with
`GET /projects/{project_id}/changes/{job}/events`, which ends with `done`, or ask again after a second:

```sh
curl -sS -H "Authorization: Bearer $KEY" \
  "$API/projects/$PROJECT/changes?from=main&to=third-server"
```

```json
{
  "before": {"total_usd": "4633.151698898794051294200000", "coverage": 0.9166666666666666, ...},
  "after": {"total_usd": "4708.881698898793881294200000", "coverage": 0.9285714285714286, ...},
  "delta_usd": "75.729999999999830000000000",
  "same_inputs": false,
  "steps": [...],
  "resources": [...],
  "deployments": [...],
  "scenes": [...],
  "summary": "The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241.",
  ...
}
```

[Comparison format](comparison.md) describes every field. `steps` are the causes, and their `usd` add up
to `delta_usd` exactly:

```json
{
 "id": "s1",
 "kind": "change",
 "address": "aws_instance.api",
 "title": "api made bigger",
 "why": "instance_type: t3.micro to t3.small",
 "usd": "7.3000000000000000",
 "file": "main.tf",
 "line": 4
}
```

`kind` is `add`, `remove` or `change` for an edit, `follow` for what moved because of one (named by
`caused_by`), `load`, `price` (a provider changed it) or `priced` (Stackweight prices it for the
first time). A version without an estimate gives 409 `not_estimated`. Each caller may start
`CHANGES_PER_HOUR` new comparisons an hour.

**Code.** `source` is `files` when both versions kept their files and the caller holds
`scan.create`, since files can hold values the results do not show. Otherwise it is `settings`: lines
rebuilt from the settings that were read.

**Branches.** Every project starts with the branch `main`. It is protected: only a maintainer can
rename it (`main` keeps finding it), and nobody can close or delete it. Names have letters, digits,
`.`, `_`, `-` and `/`, and cannot look like a scan's number or short id. Deleting a branch keeps its
scans; when no other branch has them the answer is 409 `not_merged` unless `force=true`.

**Merging.** What only one side changed since the branches parted is taken, deployment by
deployment, and so is the load definition. What both changed differently is a conflict with a `key`
(the deployment's name, or `load`); `choices` settles it, such as `{"photos": "theirs"}`. With
`dry_run` nothing is saved: the answer has the `conflicts`, and without any the `change` the merge
would make. Without it conflicts give 409 `merge_conflict`. A merge is a scan with two parents.

From a branch to a merge, with a key that has `history.write`:

```sh
post() {
  curl -sS -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
    -d "$2" "$API/projects/$PROJECT/$1"
}

post branches '{"name": "third-server", "from": "main"}'
# send a scan to the branch, then see what merging it would do:
post merges '{"from": "third-server", "dry_run": true}' | jq '.conflicts, .change.summary'
post merges '{"from": "third-server", "message": "Take the third server"}' | jq '.scan.number'
```

```text
[]
"The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241."
4
```

**Tags and earlier versions.** `PUT /projects/{project_id}/tags/launch` with `{"scan": "1"}` names a
version, and `POST /projects/{project_id}/restores` with `{"scan": "launch"}` makes a new scan of it:

```json
{"name": "launch", "scan_id": "01a2ae0c-59b5-753d-a600-f8495833c689", "number": 1, "created_at": "2026-12-25T16:34:53.084547Z"}
```

### Deployments and request flow

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /projects/{project_id}/deployments` | `scan.read` | The deployments of a branch's newest scan (`main` by default): framework, clouds, what Kubernetes runs on, role, cost, what scales in it (`scaling`, as in [the result](load-model.md#the-result)) and what each uses of the others; `overlaps`, `crossings` between clouds and the `settings`. The live deployments, the `crossings` and `shared_usd` (free allowances and charges for the whole account) add up to `total_usd` |
| `PUT /projects/{project_id}/deployments` | `project.settings.update` | Replace the settings; needs `If-Match` with the version from `ETag` |
| `GET /scans/{scan_id}/copies` | `scan.read` | Total, coverage and load of each test or staging copy |
| `GET /scans/{scan_id}/flow` | `scan.read` | One action of the load definition followed through every deployment and cloud |

```json
{
  "scan_id": "01a2ae0c-59b5-753d-a600-f8495833c689",
  "number": 1,
  "version": 0,
  "settings": {"roles": {}, "copy_of": {}, "order": [], "owners": {}, "clusters": {}, "names": {}},
  "deployments": [
    {
      "name": "photos",
      "root": "photos",
      "framework": "terraform",
      "providers": ["aws"],
      "role": "live",
      "resources": 2,
      "uses": [
        {
          "deployment": "base",
          "address": "infra:aws_sqs_queue.events",
          "label": "events queue in base"
        }
      ],
      ...
    },
    ...
  ],
  "overlaps": [],
  "crossings": [
    {"source": "aws", "target": "azure", "gb_per_month": 24333.333333333332, "adds_ms": 4.1, "usd": null}
  ],
  ...
}
```

To mark the deployment `staging` as a copy, send the version you read in `If-Match` (0 before the first
change), and all settings that should stay:

```sh
curl -sS -X PUT -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'If-Match: "0"' \
  -H 'Content-Type: application/json' -d '{"roles": {"staging": "copy"}}' \
  $API/projects/$PROJECT/deployments
```

**Settings.** `{roles, copy_of, order, owners, clusters, names}`, all by deployment name and all
optional. A deployment is part of the live system unless `roles` says `copy`; a copy has a total of
its own that is never added to the live one. `owners` says which deployment has a resource that
several declare, by its address, or `both` when they are two things. `clusters` puts a Kubernetes
deployment on a cluster's address, or on `eks`, `aks`, `gke` or `self_managed`. The settings apply to
every scan from then on. Stale settings give 409 `version_conflict`, a missing `If-Match` 428, and
marking every deployment as a copy 422 `nothing_live`.

**Crossings.** `source` and `target` are clouds. `usd` is `null` when a part of the transfer has no
known price, and `adds_ms`, the round trip, is `null` when a region is not known.

**Flow.** `?action=` picks the action (the busiest without it) and `scale=` multiplies how often it
happens. `set=name=value`, which can be repeated, works everything out with another number of the
load definition; `inputs` lists the ones the action depends on. `hops` are in order, each with its
`parent` and `level`, `per_s` at the peak, `used` (share of its fullest limit, 1 is full), `usd`,
`adds_ms` and `waits` (whether the user waits for it). A project without a load definition gives 409
`no_load`, and a `set` that names no number of it 422 `bad_value`.

```sh
curl -sS -H "Authorization: Bearer $KEY" \
  "$API/scans/$SCAN/flow?action=share_photo&scale=2&set=users=400000"
```

```json
{
  "action": "share_photo",
  "title": "Share photo",
  "scale": 2.0,
  "inputs": [
    {"name": "users", "title": "Users", "value": 400000.0, "default": 200000.0, "unit": "users"},
    ...
  ],
  "hops": [
    {
      "id": "h2",
      "parent": "h1",
      "level": 1,
      "label": "media bucket in base",
      "deployment": "base",
      "detail": "stores a file of 2 MB",
      "adds_ms": 50.0,
      "waits": true,
      ...
    },
    ...
  ],
  "waited_ms": 90.0,
  ...
}
```

Beside `hops` it has `total_usd` a month, `waited_ms`, `over` (the hops past a limit), `unpriced` and
`notes`. [Follow a request](../getting-started/request-flow.md) shows how to read it.

### Alerts

Rules, the places they go to and what they raised. [Alerts](../getting-started/alerts.md) explains them, with the JSON
and the signature of a webhook.

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /projects/{project_id}/alerts` | `scan.read` | The rules with what is open now, whether this server can send mail, and the channels. `channels` is null for a caller without `project.settings.update` |
| `GET /projects/{project_id}/alerts/history` | `scan.read` | What was raised, the newest first. `limit` (25, at most 100); pass `next` as `before` for the next page. `deliveries` is null for a caller without `project.settings.update` |
| `POST /projects/{project_id}/alerts/rules` | `project.settings.update` | Watch something: `kind`, `amount`, `percent`. At most 20 for a project |
| `PATCH /alert-rules/{rule_id}` | `project.settings.update` | Change `amount`, `percent` or `enabled`. The rule starts afresh |
| `DELETE /alert-rules/{rule_id}` | `project.settings.update` | Remove a rule. What it raised stays in the history |
| `POST /projects/{project_id}/alerts/channels` | `project.settings.update` | Add `email` with `emails`, or `slack` or `webhook` with `url`. At most 10. The answer has a webhook's `signing_key`, once |
| `PATCH /alert-channels/{channel_id}` | `project.settings.update` | Change `name`, `emails`, `url` or `enabled`; `new_signing_key` makes a new key |
| `DELETE /alert-channels/{channel_id}` | `project.settings.update` | Remove a channel and its address |
| `POST /alert-channels/{channel_id}/test` | `project.settings.update` | Send a test and answer with how it went. 10 for a person in `LOGIN_WINDOW_SECONDS`, then 429 |

`kind` is `cost_rise`, `budget`, `users`, `first_limit`, `old_prices` or `scan_failed`. `amount` is decimal text: dollars
a month, users or days. `cost_rise` takes a percentage with `percent: true`. `users` without an amount means the number
that the load definition asks for. `first_limit` and `scan_failed` take none.

| `code` | When |
| --- | --- |
| `amount_needed` | The kind needs an amount |
| `no_percent` | Only `cost_rise` can be in percent |
| `no_address`, `bad_address` | There is no address, or it is not HTTPS on the public internet |
| `not_a_member` | A mail address is not a member's |
| `wrong_kind` | A change that does not fit the kind of channel |
| `too_many` | 409: the project has as many as it can have |

### Scenarios and evaluation

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET,POST /scans/{scan_id}/scenarios` | `scan.read` / `scenario.write` | List scenarios (baseline first) and create one, empty, with content or copied from another |
| `GET,PATCH,DELETE /scenarios/{scenario_id}` | `scan.read` / `scenario.write` | One scenario |
| `POST /scenarios/{scenario_id}/evaluate` | `scan.read` | Evaluate a saved scenario and store the result |
| `POST /scans/{scan_id}/evaluate[?sweep=true][&progress=TOKEN]` | `scan.read` | Evaluate the scenario in the body without saving it; `sweep=true` also computes the load sweep |
| `GET /evaluation-progress/{token}/events` | signed in | Progress of your own inline evaluation started with `progress=TOKEN`, as server-sent events |
| `POST /scans/{scan_id}/class-suggestion` | `scan.read` | Suggest a bigger instance class for one resource under the scenario in the body |
| `GET /evaluations/{evaluation_id}` | `scan.read` | A stored evaluation, including the sweep once computed |
| `GET /scenarios/{scenario_id}/compare?with={other_id}` | `scan.read` | Cost and state differences |
| `GET /scenarios/{scenario_id}/export?format=json\|csv` | `scan.read` | Line items as CSV, or the scenario and its evaluation as JSON |

**Editing a scenario.** Scenario responses carry `ETag: "<version>"`. `PATCH` must send
`If-Match` with that value. When someone else changed the scenario first, the answer is
409 with the scenario as it is now in `current`; when `If-Match` is missing, 428. Each
successful change adds one to the version. The baseline scenario keeps its content; create a
scenario from it to change things.

**Evaluation results.** An evaluation is identified by the hash of everything it depends
on: the parsed stack, the scenario content, the pricing adjustments, the price snapshot of
each provider, the definition set source, the project's benchmark entries and the engine
version. Evaluating the same inputs again returns the stored result with `cached: true`.
`sweep_status` says whether a load sweep is `pending` (queued), `ready`, `unavailable` (the
project has no definitions, so there is no load to sweep) or `not_requested`.

An evaluation runs the load engine when the project has a definition set, then prices the
stack with the usage the load produced. The response holds:

- `estimate`: line items, totals, resource states and coverage.
- `load`: demand and flows (`routing`), demand against capacity per resource and dimension
  (`utilisation`, with the benchmark entry each capacity came from, and at the peak with the
  instances that scaling has by then), `bottlenecks`, the first to be full on top, with the
  driver scale at which each saturates (`saturation_scale`), the
  `division` of operations and monthly cost per action and resource, monthly `usage` per
  address, the derivation `trace` and `diagnostics`. `null` without definitions.
- `sweep`: utilisation and monthly cost at a series of driver scales. Interactive
  evaluations leave it out unless asked with `?sweep=true`; after a saved scenario is
  evaluated, a background job computes it and `GET /evaluations/{evaluation_id}` returns it.
- `access`: whether the stack's own rules allow each step the load takes, where a rule decides.
- `unpriced`: why each part without a price has none.
- `timeline`: the load over time, when `load_inputs.load_profile` of the scenario or `load_profile`
  of the definition set gives one; `null` otherwise. See
  [Load over time](load-model.md). A profile runs up to 31 days in at most 20,000 steps, with
  up to 20,000 points and 50 events; more gives 422.
- `notes`: what the evaluation could not do, such as changes for addresses the scan does not
  hold (ignored) or a project without definitions (no load, usage-based costs unpriced).

**Load over time.** To play a spike through a scan without saving anything, send it a scenario with a
[load profile](../definitions.md#load-profile). Here the shop has half a million users:

```sh
curl -sS -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"load_inputs": {"load_profile": {"kind": "spike", "to": 5, "rise": "2m", "hold": "40m"}}}' \
  $API/scans/$SCAN/evaluate | jq '.timeline | {profile, summary, findings}'
```

```json
{
  "profile": {"kind": "spike", "duration_s": 6420.0, "step_s": 4.458333333333333, "repeats": false, ...},
  "summary": {
    "requests": 6049300.0,
    "failed": 2361400.0,
    "error_rate": 0.39036,
    "worst_p95_ms": 60000.0,
    "worst_action": "share_photo",
    "first_problem": "infra:aws_instance.api: CPU is over capacity from 00:31 for 45 min, needing 210% at the worst. Nothing adds instances.",
    "holds": false
  },
  "findings": [
    {
      "kind": "overloaded",
      "severity": "breaks",
      "at_s": 1841.2916666666665,
      "lasts_s": 2675.0,
      "address": "infra:aws_instance.api",
      "limit": "cpu_ms_per_s",
      "label": "CPU",
      "fixes": [{"do": "infra:aws_instance.api: run 6 instances instead of 2", "holds": true, ...}],
      ...
    },
    ...
  ]
}
```

`timeline` also has the series to draw, `survival` (what holds together) and the cost of that time.
[How load is worked out](load-model.md) lists every field.

**What a scenario holds.** All of it is optional: `overrides` (`{address: {attribute: value}}`), `toggles`
(`{address: false}` switches a resource off), `added_resources`, `attribute_fills` and `variable_fills`
(values for what the parser could not know), `usage` (monthly usage figures,
`{address: {usage key: figure}}`), `load_inputs` (`driver_values`, `peak_factor`,
`load_profile` and others), `pricing` and `definition_set_version_id`. To try a bigger machine for one request:
`{"overrides": {"aws_instance.api": {"instance_type": "m6i.xlarge"}}}`.

**Progress of an inline evaluation.** A sweep takes seconds on a large stack. To show how far
it has got, pick a token of 16 to 64 letters, digits, `-` or `_` (a random one, such as 18
random bytes in base64url), send it as `?progress=TOKEN`, and read
`GET /evaluation-progress/{TOKEN}/events` while the request runs. Events are the scan events
above: `queued` ("Waiting for an evaluation worker"), `evaluating` with `step`, `done`,
`total`, `progress` and `eta_seconds`, then `done` or `failed`. The last event is replayed
to a late reader and kept for 10 minutes; a stream stays open for at most 5 minutes. Streams
are kept apart per caller, so another user cannot read yours even with the same token. The
web app opens the stream only when an evaluation is still running after 300 ms. With
`sweep=true`, one `evaluating` event with `step: "sweep"` also carries `sweep`: the sweep's
first five points (both ends, the middle and the quarters), in the same shape as the
response's `sweep`, while the other fifteen are computed. Each sweep point has `unpriced`, the
resources without a price at that scale; `total_usd` is `null` when nothing that costs money
is priced, rather than 0.

**Which definitions an evaluation uses.** The version the scenario names in
`definition_set_version_id`; otherwise the newest version of the project's default set
(`default_definition_set_id` in the project settings); otherwise the newest version of the
project's only set. A project with no set is evaluated for cost only. A scenario that names
a version from another project gets 409.

**Class suggestions.** `POST /scans/{scan_id}/class-suggestion` takes `{address, scenario,
dimension, target}` (`scenario` as for `POST /scans/{scan_id}/evaluate`, `dimension` the
resource's busiest one when left out, `target` a peak utilisation from 0.1 to 0.95, 0.7 by
default). It compares bigger classes of the resource's type: other sizes of the same family
from the active price list, and every class a benchmark entry (the project's or the
library's) names for that type and dimension. For each it gives `capacity`, the `util_peak`
the same peak demand would give, `band`, `meets_target`, `monthly_usd` and `delta_usd`
against the current class. `suggested` is the cheapest class at or under the target. A class
whose capacity no benchmark or published size gives has `capacity` and `util_peak` `null`
and is never suggested; a class without a price has `monthly_usd` and `delta_usd` `null`.
When nothing is suggested, `reason` says why (no load definitions, no capacity figure for
the current class, already under the target, or no known class fits). Nothing is stored. An
address the scenario's graph does not hold answers 409.

Interactive evaluations run in a pool of worker processes (`EVAL_WORKERS`,
`EVAL_PROCESSES`), so a slow evaluation does not hold up other requests. For unsaved scenarios one
person gets all of them but one at the same time, so that somebody at a large stack never keeps
everybody else waiting. An evaluation that still waits for its turn when its caller has closed the
connection, as the editor does with every edit that is typed over, is not begun. The result of an
unsaved evaluation, with its sweep when one was asked for, is kept in Redis by its input hash
for `EVALUATION_CACHE_MINUTES`; the same request then answers with `cached: true` and
`duration_ms: 0` without computing. A kept result without a sweep does not answer a request
for one.

**CSV export columns:** `address,type,component,category,quantity,unit,unit_price_usd,`
`monthly_usd,state,reason,sku`. Text cells that a spreadsheet would read as a formula are
prefixed with `'`.

### AI explanations

Optional and off by default; [AI explanations](../deploy/ai-explanations.md) says how to turn them on.
Only a person can ask, not an agent key (403 `agent_key_not_allowed`).

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /scans/{scan_id}/ai-status` | `scan.read` | Whether explanations can be asked for here: `available`, else `reason` (`instance_off`, `not_configured`, `org_off` or `agent_key`) with a `message`; the provider, the model and the host they are sent to |
| `POST /scans/{scan_id}/explain/preview` | `scan.read` | The exact text that would be sent (`system` and `prompt`), without sending it |
| `POST /scans/{scan_id}/explain` | `scan.read` | Ask. Answers with `text`, `provider`, `model`, `input_tokens`, `output_tokens`, `duration_ms` and `truncated` |
| `GET,PUT /admin/ai` | `instance.settings.update` | The instance's settings: `enabled`, `provider`, `model`, `base_url`, `api_key`. A key is written, never read: the answer has `api_key_set` and `api_key_last4`. Fields left out keep their value; changing the provider drops the model and the key |
| `POST /admin/ai/models` | `instance.settings.update` | The model ids a provider offers, for `{provider, base_url?, api_key?}` |
| `POST /admin/ai/test` | `instance.settings.update` | Send a short fixed prompt with the saved settings. A provider failure is `ok: false` with an `error`, not an HTTP error |

Both `explain` requests take the same body: `topic` (`overview`, `load`, `cost`, `bottlenecks`,
`division`, `access`, `resource` or `question`), and optionally `scenario`, `address` (the resource for
`resource`) and `question` (up to 500 characters, for `question`):

```sh
curl -sS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
  -d '{"topic": "question", "question": "Why is the API the first to fill up?"}' \
  $API/scans/$SCAN/explain
```

While they are off the answer is 409 with the code `ai_instance_off`, `ai_not_configured` or `ai_org_off`.
A provider that refuses, fails or takes too long gives 502 `provider_error`, and more than
`AI_REQUESTS_PER_HOUR` questions an hour 429.

### Definitions

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET,POST /projects/{project_id}/definition-sets` | `project.read` / `definitions.write` | List the project's definition sets, and create one with its first version (`{name, source_yaml, message?}`) |
| `GET,PUT /definition-sets/{set_id}` | `project.read` / `definitions.write` | One set with its newest version in full and a list of every version; `PUT {source_yaml, name?, message?}` stores the next version |
| `GET /definition-sets/{set_id}/versions/{version}` | `project.read` | One saved version with its YAML |
| `POST /definition-sets/validate` | session; `scan.read` on `scan_id` | Check `{source_yaml, scan_id?}` without saving |
| `GET /projects/{project_id}/load/versions` | `scan.read` | The newest 200 versions of the load definition the project uses, each with `message`, `author`, changed lines (`diff`), the scans that used it (`used_by`), and what it did to the newest scan (`delta_usd`, `holds_before`, `holds_after`) |
| `GET /projects/{project_id}/load/changes?from=&to=` | `scan.read` | Two versions, by number or id: changed lines, changed settings (`keys`), and the newest scan of `main` worked out with both. Counts towards `CHANGES_PER_HOUR` |

```sh
jq -n --rawfile y load.yaml '{name: "Photo shop", source_yaml: $y, message: "First version"}' \
  | curl -sS -b cookies.txt -H "X-CSRF-Token: $CSRF" -H 'Content-Type: application/json' \
      -d @- $API/projects/$PROJECT/definition-sets
```

A later version goes to `PUT /definition-sets/{set_id}`. What it did is then in
`GET /projects/{project_id}/load/changes?from=1&to=2`:

```json
{
  "before": 1,
  "after": 2,
  "keys": [{"key": "users", "before": "200000", "after": "500000"}],
  "before_usd": "4633.151698898794051294200000",
  "after_usd": "10050.88793309800146443510000",
  "delta_usd": "5417.736234199207413140900000",
  "holds_before": 397241.3793103448,
  ...
}
```

Every save compiles the YAML first and stores a new version only when it has no errors;
earlier versions are kept, so scenarios that name one still evaluate the same way. A set
with errors gets 422 with `code: "invalid_definitions"` and `diagnostics`, a list of
`{level, path, message}` such as `{"level": "error", "path": "actions.send_message.rate",
"message": "..."}`. Warnings are saved with the version and returned in `latest.warnings`.
Sources over `MAX_DEFINITIONS_BYTES` get 413; a taken name gets 409.

Validation returns `{valid, diagnostics}` with status 200 whether or not the set has errors.
With `scan_id`, every relation target that matches no resource of that scan is a warning,
and relations that route around a cycle of the scan's resources are errors.

### Benchmarks

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /benchmarks?type=&dimension=` | session | The shipped library, each entry with its source |
| `GET /projects/{project_id}/benchmarks?type=&dimension=` | `project.read` | The project's imported results, then the library under them |
| `POST /projects/{project_id}/benchmarks/import` | `benchmarks.import` | Import a tool's output as the project's results |
| `DELETE /projects/{project_id}/benchmarks/{entry_id}` | `benchmarks.import` | Remove one imported entry |

Each item of the project list is `{scope, shadowed, entry}`: `scope` is `project` or
`library`, and `shadowed` is true for a library entry when a project entry applies to every
resource it applies to, so the library figure is not used in this project.

**Importing results.** Send `multipart/form-data` with:

- `file`: the tool's output: pgbench or sysbench text, a k6 JSON summary
  (`--summary-export` or `handleSummary`), or JMeter CSV results or a saved Summary or
  Aggregate Report.
- `tool`: `pgbench`, `sysbench`, `k6` or `jmeter`.
- `match`: a JSON object naming the configuration that was tested, with at least
  `provider` and `type`, for example
  `{"provider": "aws", "type": "aws_db_instance", "instance_class": "db.r6g.large"}`.
- `retrieved` (optional): the day of the run, `YYYY-MM-DD`; today when left out.

The figures become `user_measured` entries that override the library for resources
matching `match`, and are used by the project's next evaluations. Importing the same run
again replaces its entries. Files over `MAX_BENCHMARK_IMPORT_BYTES` get 413; output that
cannot be read gets 422 with the reason.

### Catalog

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /catalog/options?provider=&type=&attribute=&region=` | session | Allowed values for an attribute, such as the instance types offered in a region |

Values come from the active price snapshot: the type's cost model names the price attribute
that holds the resource attribute (`instance_type` on `aws_instance` is the price list's
`instanceType`). `attribute=region` lists the regions with prices for the type. The answer
is `{provider, type, attribute, region, values, snapshot_id, reason, truncated}`; `values`
is empty with a `reason` when there is no active snapshot or no price attribute lists the
attribute, and holds at most 1,000 values (`truncated` says when there were more).

### Pricing

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /pricing/status` | session | Active and latest snapshot per provider |
| `POST /pricing/refresh` | `instance.pricing.refresh` | Queue a download for the listed providers (`{"providers": ["aws", "vercel"], "force": false}`); every provider when the list is left out |
| `POST /pricing/import?force=false` | `instance.pricing.refresh` | Upload a snapshot file (gzip) and queue its import |
| `GET /pricing/library` | `instance.pricing.refresh` | Every kept snapshot per provider (source, state, plain failure reason, rows, estimated disk), the refresh schedule's next runs and the table's disk use |
| `GET /pricing/coverage?provider=aws` | `instance.pricing.refresh` | Rows of a snapshot (the active one, or `snapshot_id`) by service and by region, and the regions `PRICING_REGIONS` names that have no rows |
| `GET /pricing/search?provider=aws&service=&region=&sku=&q=&term=&limit=50&cursor=` | `instance.pricing.refresh` | Price rows ordered by SKU; needs a service, a region or a SKU; `next_cursor` gives the next page; stopped after five seconds (422 `search_timeout`) |
| `GET /pricing/own` | `instance.pricing.refresh` | The [own prices](../getting-started/own-prices.md) of every project, with the project and its organisation |
| `PUT, DELETE /pricing/own/{project_id}/{price_id}` | `instance.pricing.refresh` | Change or remove one of them |
| `GET, POST /projects/{project_id}/own-prices` | `project.read` / `project.settings.update` | A project's own prices, and a new one: `type`, `component` (left out for the whole resource), `region`, `amount`, `unit`, `per`, `currency`, `usd_rate`, `note` and `replaces`. The server adds who entered it and when. 409 when there is one for the same charge and region |
| `PUT, DELETE /projects/{project_id}/own-prices/{price_id}` | `project.settings.update` | Change or remove one. All changes are in the audit log as `project.own_price.added`, `.changed` and `.removed` |
| `GET /pricing/rows/{provider}/{sku}?snapshot_id=` | session | Every tier of one SKU in a snapshot: the price a line item was priced with. Open to every signed-in user, since price rows are the providers' public prices |

### Instance administration

Superadmins only; everyone else gets 403.

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `GET /admin/users` | `instance.users.manage` | Every user, by email, with `disabled`, `is_superadmin`, `totp_enabled` and their organisation slugs |
| `PATCH /admin/users/{user_id}` | `instance.users.manage` | `{"disabled": true}` disables an account and ends its sessions; `{"is_superadmin": false}` revokes instance administration |
| `GET,POST /admin/scanner-keys`, `DELETE /admin/scanner-keys/{key_id}` | `instance.settings.update` | Keys for the [cloud scanner](../deploy/security-scan.md) that work for every project with a sign-in of its own; the secret is returned once, on creation |
| `GET /admin/orgs` | `instance.settings.update` | Every organisation with `member_count` and `project_count` |
| `GET /admin/audit` | `instance.settings.update` | Events of no organisation (instance administration, password resets, mail tests), with the same filters and paging as an organisation's audit log |
| `GET /admin/mail` | `instance.settings.update` | The mail `provider` (`none`, `smtp`, `gmail` or `resend`), whether it is `enabled`, the `sender`, the SMTP host, port and security, and whether `password_reset` works. Never a credential |
| `POST /admin/mail/test` | `instance.settings.update` | Send a test message to `{"to": "..."}`, or to the caller with `{}`. Answers `{"sent", "provider", "to", "error"}`; a provider failure is `sent: false` with a safe `error`, not an HTTP error. Ten per sign-in window, then 429 |

The last enabled superadmin cannot be disabled or demoted (409 with `code` `last_superadmin`),
and nobody can disable their own account (409 with `code` `cannot_disable_self`). Each change
is written to the audit log as `instance.user.disabled`, `instance.user.enabled`,
`instance.user.superadmin_granted` or `instance.user.superadmin_revoked`, with no
organisation.

### Health

| Method and path | Who | Purpose |
| --- | --- | --- |
| `GET /healthz` | anyone | The process is running |
| `GET /readyz` | anyone | PostgreSQL and Redis answer (503 otherwise); `evaluation` reads `restarted` after stopped evaluation processes were replaced |
| `GET /metrics` | `METRICS_ALLOWED_CIDRS` | [Prometheus metrics](../deploy/homelab.md#metrics) |

These three are at the root of the API, not under `/api/v1`, and a reverse proxy should not route them.

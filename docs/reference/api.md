# HTTP API

The server's API lives under `/api/v1`. Bodies are JSON except zip uploads, agent
submissions and price snapshot imports. The full description, with every request and
response schema, is the OpenAPI document:

- served by a running server at `/api/v1/openapi.json`, with an interactive view at
  `/api/v1/docs`;
- checked into the repository as `apps/web/lib/api/openapi.json`. CI fails when it does not
  match the server code; regenerate it with
  `uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json`.

## Authentication

| Caller | How | Notes |
|---|---|---|
| A person | The `sw_session` cookie set by `POST /api/v1/auth/login` (or single sign-on) | Requests other than `GET`, `HEAD` and `OPTIONS` must send the `X-CSRF-Token` header with the value of the `sw_csrf` cookie. |
| The scan agent | `Authorization: Bearer swk_...` | An agent key can only call `GET /api/v1/agent/whoami` and submit scans to its own project. |

## Errors

Every error is an RFC 9457 problem document with media type `application/problem+json`:

```json
{
  "type": "about:blank",
  "title": "Not found",
  "status": 404,
  "detail": "The scan does not exist or you cannot see it.",
  "code": "optional_machine_readable_code"
}
```

| Status | Meaning |
|---|---|
| 400 | The body could not be read (bad multipart or gzip data). |
| 401 | Not signed in, or the credentials are not valid. |
| 403 | You can see the object but your role does not allow the action. |
| 404 | The object does not exist, or you cannot see it. The API never says which. |
| 409 | Conflict, such as a stale scenario version (the body has `current`). |
| 413 | The body passed a size limit. Uploads, agent submissions and snapshot imports have their own limits; every other body is limited by `MAX_REQUEST_BODY_BYTES`. |
| 415 | The body is not in a format the endpoint reads. |
| 422 | The request is not valid; `errors` lists each problem with its location. |
| 428 | `If-Match` is missing. |
| 429 | Rate limited; `Retry-After` says when to try again. |

Responses never contain stack traces or file contents.

## Endpoints

Permissions are those of the design's permission table: organisation roles (owner, admin,
member) and project roles (maintainer, editor, viewer) granted to users or teams.

### Sign-in

| Method and path | Who | Purpose |
|---|---|---|
| `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` | anyone / session | Sign in, sign out, the signed-in user |
| `POST /auth/password` | session | Change the password; ends other sessions |
| `POST /auth/mfa/totp/setup`, `POST /auth/mfa/totp/confirm`, `DELETE /auth/mfa/totp` | session | Set up or turn off the authenticator app |
| `POST /auth/mfa/totp/verify` | sign-in challenge | Second sign-in step |
| `GET /auth/oidc/login`, `GET /auth/oidc/callback` | anyone | Single sign-on |

### Organisations, teams and projects

| Method and path | Permission | Purpose |
|---|---|---|
| `GET,POST /orgs` | session | List and create organisations |
| `GET,PATCH,DELETE /orgs/{org_id}` | `org.read` / `org.settings.update` / `org.delete` | One organisation; `GET` includes `my_permissions` |
| `GET,POST /orgs/{org_id}/members`, `PATCH,DELETE /orgs/{org_id}/members/{user_id}` | `org.read` / `org.members.manage` | Members and roles |
| `GET,POST /orgs/{org_id}/invites`, `DELETE /orgs/{org_id}/invites/{invite_id}`, `POST /invites/{token}/accept` | `org.members.manage` / invitee | Invitations |
| `GET /orgs/{org_id}/audit` | `org.audit.read` | Audit log |
| `GET,POST /orgs/{org_id}/teams`, `PATCH,DELETE /teams/{team_id}`, `PUT,DELETE /teams/{team_id}/members/{user_id}` | `org.read` / `org.teams.manage` | Teams |
| `GET,POST /orgs/{org_id}/projects` | `org.read` / `project.create` | Projects |
| `GET,PATCH,DELETE /projects/{project_id}` | `project.read` / `project.settings.update` / `project.delete` | One project; `GET` includes `my_permissions` |
| `GET,PUT /projects/{project_id}/grants`, `DELETE /projects/{project_id}/grants/{grant_id}` | `project.read` / `project.access.manage` | Access grants; `PUT` replaces the whole list |
| `GET,POST /projects/{project_id}/agent-keys`, `DELETE .../agent-keys/{key_id}` | `agentkey.manage` | Agent keys; the secret is returned once, on creation |
| `GET /agent/whoami` | agent key | The key's project and expiry |

### Scans

| Method and path | Permission | Purpose |
|---|---|---|
| `POST /projects/{project_id}/scans/upload` | `scan.create` | Upload a zip archive; answers 202 with the queued scan |
| `POST /projects/{project_id}/scans/agent` | agent key of the project | Submit a gzip `ParsedStack`; answers 202 |
| `GET /projects/{project_id}/scans` | `scan.read` | The project's scans, newest first |
| `GET,DELETE /scans/{scan_id}` | `scan.read` / `scan.delete` | One scan |
| `GET /scans/{scan_id}/events` | `scan.read` | Progress as server-sent events |
| `GET /scans/{scan_id}/graph` | `scan.read` | Resources, edges, containment groups and security group hulls for the diagram |
| `GET /scans/{scan_id}/unknowns` | `scan.read` | Values the parser could not resolve, and its warnings |

**Uploads.** Send the archive as the body with `Content-Type: application/zip`, or as the
field `file` of a `multipart/form-data` body. The size is counted while the body arrives
(`MAX_UPLOAD_BYTES`, 413 when passed) and the first bytes must be a zip header (415
otherwise). The archive is parsed by a worker, which extracts only files the parsers read
and deletes the archive afterwards unless the project keeps uploads.

**Agent submissions.** The body is a `ParsedStack` document compressed with gzip. Both the
compressed size and the decompressed size are limited while reading. The document must
match the published schema exactly (unknown fields give 422) and have `schema_version`
`1.0`. Resource types the catalog does not know are kept for the diagram, listed as
`unknown_type` warnings and never priced. Each key may submit
`AGENT_SUBMISSIONS_PER_HOUR` scans per hour.

**Progress events.** `GET /scans/{scan_id}/events` answers `text/event-stream`. The first
event is the last one stored for the scan, so a client that connects late still sees where
the scan is; the stream ends after `done` or `failed`. Each event's data is JSON:

```json
{"stage": "parsing", "message": "Parsing", "progress": null, "at": "2026-12-20T10:00:00Z"}
```

Stages, in order: `queued`, `extracting`, `parsing`, `building_graph`, `evaluating`, then
`done` or `failed`.

### Scenarios and evaluation

| Method and path | Permission | Purpose |
|---|---|---|
| `GET,POST /scans/{scan_id}/scenarios` | `scan.read` / `scenario.write` | List scenarios (baseline first) and create one, empty, with content or copied from another |
| `GET,PATCH,DELETE /scenarios/{scenario_id}` | `scan.read` / `scenario.write` | One scenario |
| `POST /scenarios/{scenario_id}/evaluate` | `scan.read` | Evaluate a saved scenario and store the result |
| `POST /scans/{scan_id}/evaluate` | `scan.read` | Evaluate the scenario in the body without saving it |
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
each provider and the engine version. Evaluating the same inputs again returns the stored
result with `cached: true`. `sweep_status` says whether a load sweep is `pending` (queued),
`ready`, `unavailable` (the engine cannot compute one) or `not_requested`.

The current engine estimates cost only. Usage-based costs stay unpriced with a note until
the load engine is connected; the response's `notes` say so.

**CSV export columns:** `address,type,component,category,quantity,unit,unit_price_usd,`
`monthly_usd,state,reason,sku`. Text cells that a spreadsheet would read as a formula are
prefixed with `'`.

### Pricing

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /pricing/status` | session | Active and latest snapshot per provider |
| `POST /pricing/refresh` | `instance.pricing.refresh` | Queue a download for the listed providers (`{"providers": ["aws"], "force": false}`) |
| `POST /pricing/import?force=false` | `instance.pricing.refresh` | Upload a snapshot file (gzip) and queue its import |

### Health

| Method and path | Who | Purpose |
|---|---|---|
| `GET /healthz` | anyone | The process is running |
| `GET /readyz` | anyone | PostgreSQL and Redis answer (503 otherwise) |
| `GET /metrics` | `METRICS_ALLOWED_CIDRS` | Prometheus metrics |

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
| The scan agent | `Authorization: Bearer swk_...` | An agent key works on its own project only: `GET /api/v1/agent/whoami`, submitting scans, and what its scopes allow (`results.read` reads scans and results, `scans.manage` renames and deletes scans). |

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
| `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` | anyone / session | Sign in, sign out, the signed-in user. Login takes `{"email", "password", "remember"}`; `remember: true` ("Keep me signed in") sets persistent cookies for `SESSION_REMEMBER_DAYS`, otherwise the cookies end with the browser |
| `POST /auth/password` | session | Change the password; ends other sessions |
| `GET /auth/config` | anyone | What the sign-in page may offer: `{"oidc": {"enabled"}, "password_reset", "remember_days"}`. `password_reset` is true when a mail provider is configured; `remember_days` is how long "Keep me signed in" lasts |
| `POST /auth/password-reset/request` | anyone | `{"email"}`. Always 202 with the same `{"detail"}`, whether or not the address has an account. An enabled account that signs in with a password gets a link to `/reset-password?token=...`, valid once for 30 minutes; a newer request replaces older links |
| `POST /auth/password-reset/check` | anyone | `{"token"}`: 204 while the link works, 400 with `code` `reset_token_invalid` otherwise |
| `POST /auth/password-reset/confirm` | anyone | `{"token", "new_password"}` (12 to 1024 characters): 204, the link is used up and every session of the account ends; nobody is signed in. A second factor stays on. 400 `reset_token_invalid` for an unknown, used, replaced or expired link |
| `POST /auth/mfa/totp/setup`, `POST /auth/mfa/totp/confirm`, `DELETE /auth/mfa/totp` | session | Set up or turn off the authenticator app |
| `POST /auth/mfa/totp/verify` | sign-in challenge | Second sign-in step. Keeps the `remember` choice of the password step unless the body sets `remember` |
| `GET /auth/oidc/login`, `GET /auth/oidc/callback` | anyone | Single sign-on; `GET /auth/oidc/login?remember=true` keeps the session signed in |

Reset requests are limited to 10 per client address and 5 per email address in each
`LOGIN_WINDOW_SECONDS` window, and link checks and uses to 20 per client address; past that
the answer is 429 with `Retry-After`. The audit log records `password_reset.requested` for
accounts that got a link and `password_reset.completed` for each reset, with no
organisation. Without mail, an administrator runs `stackweight-server reset-password`.

### Organisations, teams and projects

| Method and path | Permission | Purpose |
|---|---|---|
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
| `GET,POST /projects/{project_id}/agent-keys`, `DELETE .../agent-keys/{key_id}` | `agentkey.manage` | Agent keys with their `scopes` (`scan.submit`, `results.read`); the secret is returned once, on creation |
| `GET /agent/whoami` | agent key | The key's project and expiry |

`my_role` is the caller's effective project role: `maintainer` for organisation owners and
admins, otherwise the highest role a direct or team grant gives them, or `null` when no role
reaches them. Grants count only while the user is a member of the organisation.
`my_permissions` lists every project permission the caller holds. The list computes both for
all projects with a fixed number of queries, so a client needs no request per project.

`PATCH /projects/{project_id}` with `{"settings": {...}}` changes only the keys it lists:
`retain_uploads` (keep uploaded archives after parsing), `apply_free_allowances` (take the
providers' always-free monthly allowances off estimates, on by default), `discounts`
(percent per provider, for example `{"aws": "8"}`; the map is replaced whole, so `{}`
clears it), `credits` (dollars a month per provider, for example `{"aws": "100"}`, replaced
whole too), `month_hours` (1 to 744, 730 by default) and `commitments`
(up to 20 of `{provider, kind, coverage_percent, term_years, payment, discount_percent}`, with
`kind` `savings_plan` or `reserved`, `term_years` 1 or 3 and `payment` `no_upfront`,
`partial_upfront` or `all_upfront`; `discount_percent` is optional and says what the
commitment saves when the price list does not hold its rate). Percentages run from 0 to 100;
anything else, or an unknown key, answers 422.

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
|---|---|---|
| `POST /projects/{project_id}/scans/upload` | `scan.create` | Upload a zip archive; answers 202 with the queued scan |
| `POST /projects/{project_id}/scans/agent` | agent key of the project | Submit a gzip `ParsedStack`; answers 202 with the scan and its `web_url` |
| `GET /projects/{project_id}/scans` | `scan.read` | The project's scans, newest first; each carries `summary` from its latest baseline evaluation (`evaluated_at`, `monthly_usd`, `coverage_score`, `top_bottleneck`), or `null` before one exists |
| `GET,PATCH,DELETE /scans/{scan_id}` | `scan.read` / `scan.update` / `scan.delete` | One scan. Each scan has `number` (its number in the project, never reused), `name`, `display_name` (the name or `Scan #N`) and `parent_scan_id` (the scan it was edited from). `GET` also returns `web_url`, the scan's page in the web app. `PATCH` takes `{name}` (`null` or blank removes it). `DELETE` also removes the kept upload; the user who uploaded a scan may delete it while holding `scan.create`. Renames and deletes are audited |
| `GET /scans/{scan_id}/files` | `scan.create` | The files of an uploaded scan that the parser reads, from its kept archive: `available`, `unavailable_reason` (`agent` or `not_kept`), `keeps_uploads`, `editable_limit_bytes` and `files` (`path`, `size`, `editable`) |
| `GET /scans/{scan_id}/files/content?path=` | `scan.create` | One editable file as text; 404 for no such file, 422 for an unsafe path or a file too large or not UTF-8 |
| `POST /scans/{scan_id}/revisions` | `scan.create` | Save edited files as a new scan: `{changes: [{path, content}], deleted: [path], name}`. Answers 202 with the new queued scan, whose `parent_scan_id` is this scan; it is parsed and evaluated like an upload. 409 when the scan's files are not kept or it came from the agent, 413 past the upload limit, 422 for an unsafe path, a file type the parsers do not read, a file over 1 MiB, or no change. Audited as `scan.revised` |
| `GET /scans/{scan_id}/events` | `scan.read` | Progress as server-sent events |
| `GET /scans/{scan_id}/graph` | `scan.read` | Resources, edges, containment groups and security group hulls for the diagram, with the services the load definitions name (`definition_set_version_id`, or the project's definitions) |
| `GET /scans/{scan_id}/access` | `scan.read` | Who can reach each resource, what each role may do through its policies, and the findings worth a look; takes `definition_set_version_id` too |
| `GET /scans/{scan_id}/unknowns` | `scan.read` | Values the parser could not resolve, and its warnings |

**Uploads.** Send the archive as the body with `Content-Type: application/zip`, or as the
field `file` of a `multipart/form-data` body. The size is counted while the body arrives
(`MAX_UPLOAD_BYTES`, 413 when passed) and the first bytes must be a zip header (415
otherwise). The archive is parsed by a worker, which extracts only files the parsers read
and deletes the archive afterwards unless the project keeps uploads.

**Agent submissions.** The body is a `ParsedStack` document compressed with gzip. Both the
compressed size and the decompressed size are limited while reading. The document must
match the published schema exactly (unknown fields give 422) and have `schema_version`
`1.0` or `1.1`. Resource types the catalog does not know are kept for the diagram, listed as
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

While the baseline is `evaluating`, events come every quarter second or so and also carry
the engine's step, its counts, the fraction of the evaluation done (`progress`) and the
seconds left once they can be estimated:

```json
{"stage": "evaluating", "message": "Load sweep: point 7 of 20", "progress": 0.35,
 "step": "sweep", "done": 6, "total": 20, "eta_seconds": 12.3, "at": "2026-12-23T10:00:00Z"}
```

`step` is `scenario`, `load`, `saturation`, `pricing` or `sweep`; `done` and `total` are
`null` for steps that have one part. `eta_seconds` is `null` until there is enough to go on.

### Scenarios and evaluation

| Method and path | Permission | Purpose |
|---|---|---|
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
  (`utilisation`, with the benchmark entry each capacity came from), `bottlenecks` ranked by
  peak utilisation with the driver scale at which each saturates (`saturation_scale`), the
  `division` of operations and monthly cost per action and resource, monthly `usage` per
  address, the derivation `trace` and `diagnostics`. `null` without definitions.
- `sweep`: utilisation and monthly cost at a series of driver scales. Interactive
  evaluations leave it out unless asked with `?sweep=true`; after a saved scenario is
  evaluated, a background job computes it and `GET /evaluations/{evaluation_id}` returns it.
- `notes`: what the evaluation could not do, such as changes for addresses the scan does not
  hold (ignored) or a project without definitions (no load, usage-based costs unpriced).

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
`EVAL_PROCESSES`), so a slow evaluation does not hold up other requests. The result of an
unsaved evaluation, with its sweep when one was asked for, is kept in Redis by its input hash
for `EVALUATION_CACHE_MINUTES`; the same request then answers with `cached: true` and
`duration_ms: 0` without computing. A kept result without a sweep does not answer a request
for one.

**CSV export columns:** `address,type,component,category,quantity,unit,unit_price_usd,`
`monthly_usd,state,reason,sku`. Text cells that a spreadsheet would read as a formula are
prefixed with `'`.

### Definitions

| Method and path | Permission | Purpose |
|---|---|---|
| `GET,POST /projects/{project_id}/definition-sets` | `project.read` / `definitions.write` | List the project's definition sets, and create one with its first version (`{name, source_yaml}`) |
| `GET,PUT /definition-sets/{set_id}` | `project.read` / `definitions.write` | One set with its newest version in full and a list of every version; `PUT {source_yaml, name?}` stores the next version |
| `GET /definition-sets/{set_id}/versions/{version}` | `project.read` | One saved version with its YAML |
| `POST /definition-sets/validate` | session; `scan.read` on `scan_id` | Check `{source_yaml, scan_id?}` without saving |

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
|---|---|---|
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
|---|---|---|
| `GET /catalog/options?provider=&type=&attribute=&region=` | session | Allowed values for an attribute, such as the instance types offered in a region |

Values come from the active price snapshot: the type's cost model names the price attribute
that holds the resource attribute (`instance_type` on `aws_instance` is the price list's
`instanceType`). `attribute=region` lists the regions with prices for the type. The answer
is `{provider, type, attribute, region, values, snapshot_id, reason, truncated}`; `values`
is empty with a `reason` when there is no active snapshot or no price attribute lists the
attribute, and holds at most 1,000 values (`truncated` says when there were more).

### Pricing

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /pricing/status` | session | Active and latest snapshot per provider |
| `POST /pricing/refresh` | `instance.pricing.refresh` | Queue a download for the listed providers (`{"providers": ["aws", "vercel"], "force": false}`); every provider when the list is left out |
| `POST /pricing/import?force=false` | `instance.pricing.refresh` | Upload a snapshot file (gzip) and queue its import |
| `GET /pricing/library` | `instance.pricing.refresh` | Every kept snapshot per provider (source, state, plain failure reason, rows, estimated disk), the refresh schedule's next runs and the table's disk use |
| `GET /pricing/coverage?provider=aws` | `instance.pricing.refresh` | Rows of a snapshot (the active one, or `snapshot_id`) by service and by region, and the regions `PRICING_REGIONS` names that have no rows |
| `GET /pricing/search?provider=aws&service=&region=&sku=&q=&term=&limit=50&cursor=` | `instance.pricing.refresh` | Price rows ordered by SKU; needs a service, a region or a SKU; `next_cursor` gives the next page; stopped after five seconds (422 `search_timeout`) |
| `GET /pricing/rows/{provider}/{sku}?snapshot_id=` | session | Every tier of one SKU in a snapshot: the price a line item was priced with. Open to every signed-in user, since price rows are the providers' public prices |

### Instance administration

Superadmins only; everyone else gets 403.

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /admin/users` | `instance.users.manage` | Every user, by email, with `disabled`, `is_superadmin`, `totp_enabled` and their organisation slugs |
| `PATCH /admin/users/{user_id}` | `instance.users.manage` | `{"disabled": true}` disables an account and ends its sessions; `{"is_superadmin": false}` revokes instance administration |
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
|---|---|---|
| `GET /healthz` | anyone | The process is running |
| `GET /readyz` | anyone | PostgreSQL and Redis answer (503 otherwise); `evaluation` reads `restarted` after stopped evaluation processes were replaced |
| `GET /metrics` | `METRICS_ALLOWED_CIDRS` | Prometheus metrics |

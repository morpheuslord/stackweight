# Web app

The web app in `apps/web` talks to the Stackweight server on its own origin. Every screen
uses the server's data except the instance user list, which the server does not serve yet.
Mock mode runs every screen on a sample stack (a dating app on AWS) without a server and
labels it "Mock data".

## Screens

Captured in mock mode at 1440 by 900 with `pnpm screenshots` (see
[Refreshing the screenshots](#refreshing-the-screenshots)).

![The scan workspace with the Load lens: drivers, the diagram and the inspector.](../assets/screenshots/workspace-load-light.png)

The scan workspace. Drivers on the left set the business activity; the diagram draws the
stack as nested frames with a capacity meter on each resource; the inspector shows the
selected resource's settings, load at peak and the derivation of each figure.

![The same workspace in the dark theme with the inspector open on db primary.](../assets/screenshots/inspector-dark.png)

The dark theme, with a resource found through the search box and opened in the inspector.

![The Cost lens: each resource shows its monthly cost, and billable paths between zones are dashed.](../assets/screenshots/workspace-cost-light.png)

The Cost lens. Lenses switch with the buttons above the diagram, and Combine overlays them.

![The Flow view: the same stack without frames, laid out by request flow.](../assets/screenshots/workspace-flow-light.png)

Next to the search box, Network, Flow, Load flow, Over time, Requests and Flat pick how the stack
is drawn: nested frames (provider, region, network, zone, subnet), request flow only with no
frames, the traffic your load definition sends (below), the load played hour by hour (below), each
request step by step (below), or a sortable table of the resources with their load and monthly cost. The choice is remembered in the browser for each person. The
charts open from the status bar at the foot.

Under the Load lens every resource on a traffic path shows how loaded it is. A resource with
a capacity figure shows its utilisation at peak with its band (under 60%, 60 to 90%, over
90%). One without a capacity figure shows its share of the stack's traffic instead, for
example `15% · 1,500/s`: 15% of all the requests the stack's resources handle, 1,500 per
second at average load. A resource no traffic reaches says "no traffic"; free resources stay
folded into their chips.

### Load flow

![The Load flow view: drivers on the left, the services the load definition names, and where the traffic ends.](../assets/screenshots/workspace-loadflow-light.png)

Load flow draws the traffic itself. Traffic enters on the left, moves through the services
your load definition names, and ends at storage or outside. Thicker lines carry more
requests.

- **Entries** (first column) are your drivers, one node each, with the events per second
  their actions add up to and the actions they start. An action is drawn from the rate
  driver it reads (`page_views` per user), or from its count driver when it reads no rate.
- **Processing** columns follow the relations in the load definition hop by hop (load
  balancer, API instances, cache, database, NAT gateway). Each node shows its utilisation at
  peak with its band, or a share bar when it has no capacity figure, and its share of the
  stack's traffic with its rate (`25% of traffic · 2,500/s`).
- **Where it ends** (last column) holds the outputs: storage, databases and anything outside
  the stack (the internet through a gateway, or a third-party service).
- Line width follows requests per second on a log scale with a floor, so a quiet path stays
  visible. The busiest lines print their rate. A dashed line carries only bytes (logs, for
  example), with no counted request alongside.
- The top three bottlenecks carry their rank; rank 1 is marked "most load".
- Resources the definition sends no traffic to sit in "Not on a traffic path" under the
  flow, managed ones first. Pick one to open it in the inspector.

To follow one driver, pick it under **Trace** above the flow, hover its entry, or focus the
entry and press Enter. Only that driver's path stays drawn in full, with its own rate on
each line; everything else recedes. Arrow keys move between entries and resources, Enter on
a resource opens the inspector and Escape clears the trace and the selection. With reduced
motion off, small marks run along the traced lines.

Rates on the lines are averages; utilisation on the nodes is at peak (the peak factor is in
the key). With no load definition, or one that routes nothing to this stack, the view says
so instead of drawing an empty canvas.

### Over time

![The load played hour by hour: what breaks, when, why and what helps.](../assets/screenshots/workspace-overtime-light.png)

Over time plays a load through the scan step by step. Pick a shape (a day, a week, a spike, a
ramp, a launch or steady), change its few numbers, and read what breaks first, when, why, what
would help and what that time costs. Under it is how long each action takes at average load and at
the peak. [Load over time](history.md#load-over-time) explains every part of it.

### Requests

![One request step by step: the way in, the work and the waiting on a time axis, the bytes, the cost and the rules.](../assets/screenshots/workspace-requests-light.png)

Requests draws what happens inside one action, when the load definition gives it a
[`request`](../definitions.md#requests). The list on the left holds every request with its
monthly cost, its rate and its time. The drawing on the right shows the chosen one:

- **The way in**: the client, each thing the request passes through (a CDN, a load
  balancer) and what handles it, with the bytes that arrive.
- **The steps**, in order, on a time axis. A solid bar is work on the CPU; a hatched bar is
  waiting for an answer. Each step has the bytes it sends and brings back, its part of the
  monthly cost, and whether the stack's own rules allow it: "allowed", "blocked" with the
  reason, or "not known". Times and sizes the definition left out are marked as assumed.
- **The reply**, with its bytes, and the cost of what the request passes through and of what
  handles it.

A cost that leaves out something with no known price reads "at least", and a step with no
known price reads "unknown". Pick a resource in the drawing to open it in the inspector.

### Who can reach what

![The Access lens: a mark on every resource for who can reach it, and the points worth a look on the right.](../assets/screenshots/outside-access-light.png)

The **Access** lens (key 5) marks every resource with who can reach it, read from the
stack's own rules: the internet, only Cloudflare, only CloudFront, named addresses, or its
own network. A path of the load that a security group or a role would block is drawn as
blocked, and one the rules say nothing about as not known. In the inspector the **Access**
tab lists the rule behind each answer and what the resource's role may do, and **Whole
stack** sums it up with the points worth a look. The same map is available as
[`stackweight access`](../reference/cli.md#stackweight-access) and in the API.

### Services outside the stack

![Outside services and a hosted database drawn beside the AWS stack that calls them.](../assets/screenshots/outside-network-light.png)

Services the app calls but the code does not declare (a payment API, a hosted database) are
drawn next to the clouds, and clients get a node of their own, so the diagram runs from the
client through every platform to the last service. See
[Map everything outside the stack](outside-services.md).

### The inspector

![The inspector summing up the whole stack under the Load view.](../assets/screenshots/inspector-summary-light.png)

The column on the right explains what you are looking at in plain sentences. With nothing
selected it sums up the whole stack for the view picked above the diagram; with a resource
selected, **Selected resource** and **Whole stack** at its top switch between the two, and
picking another resource shows that resource again. With views combined, it shows one
summary per view. Every resource it names is a button that selects that resource, and
**The figures behind this** opens the raw numbers the sentences come from.

- **Load**: how many requests a second enter the stack at peak and on average, where each
  driver's traffic comes in, the busiest resources with how close each is to its capacity
  ("getting close to its limit", "over its capacity"), and what carries traffic without a
  capacity figure, with the reason.
- **Cost**: the monthly total and its range, the biggest costs with their share, the costs
  that are easy to miss (NAT processing, cross-zone transfer, public addresses), and what has
  no price and why. A total with unpriced parts reads "at least"; with nothing priced it
  reads unknown, never $0.
- **Bottlenecks**: what runs out first, on which dimension, and at what multiple of today's
  load it fills up; what would help, including a bigger class with its load at peak and its
  price difference where one is known; and what runs out next.
- **Division**: how cost and traffic split by region, network, subnet, kind of service
  (servers, databases, load balancers) and driver.

A selected resource opens with a few sentences on what and where it is, how busy it gets at
peak, whether it is a bottleneck and what it costs. Its **Attributes** tab names each setting
in words ("Instance class", "Multi AZ") with where the value came from; the names as the code
spells them sit under **The raw values**. The text is worked out from the estimate in the
browser, the same way every time.

The diagram keeps every node in place when the estimate changes: moving a driver updates the
meters, costs and the inspector without laying the stack out again, so the zoom, scroll and
selection stay where you left them.

### Charts

The Charts switch at the right of the status bar opens a sheet of charts over the scenario
as it is edited. Every chart has "Show table" with the same numbers, and a chart with nothing
to draw says why in a sentence instead of drawing an empty frame.

- **Overview** puts the division sankey, the capacity chart and the load sweep side by side.
- **Division** is a sankey from drivers to actions to resources, in operations per second.
  Each label is one line, name then rate, and neighbouring nodes keep a label line apart, so
  labels never draw over each other; a long name is cut with an ellipsis and the tooltip
  gives it whole. A column with many nodes makes the chart taller.
- **Bottlenecks** shows capacity used at peak for every resource and dimension that has a
  capacity figure. With three dimensions or more and a few resources it is a radar;
  otherwise (one or two dimensions, or many resources) it is a bar per resource and
  dimension, busiest first, in the band's colour and pattern (solid under 60%, hatched from
  60 to 90%, dotted over 90%) with the percentage printed. Under it a sentence names the
  resources that have no capacity figure, so they cannot be assessed.
- **Cost sunburst** splits the monthly cost by provider, service, resource and component,
  darkest at the centre; items without a price are counted under it.
- **Nodes and pods** is there for stacks with Kubernetes workloads. It lists each node pool
  with its machine type, its nodes and how much of their CPU and memory the pods ask for, then
  each workload's pods and its share of the nodes' cost, the room nobody asks for, and pods
  that find no node.
- **Load sweep** and **Heatmap** show utilisation, and the monthly cost, from 0.1 to 5 times
  today's load. The busiest eight lines and twelve rows are drawn and the table lists all.
  A scale where nothing is priced leaves a gap in the cost line rather than reading $0.
  The sweep is computed when the charts are open; its first five points (both ends, the
  middle and the quarters) are drawn as soon as they arrive, and the rest fill in.
- **Waterfall** steps from one scenario's total to another's when Compare is on: the ten
  largest changes each get a step, and the rest are summed in "Other changes".

![Sign in, with a section drawing of load on a stack.](../assets/screenshots/sign-in-light.png)

![Instance administration: the price library with each provider's pull, coverage and search.](../assets/screenshots/admin-dark.png)

### Refreshing the screenshots

```sh
cd apps/web
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm build
pnpm screenshots
```

`pnpm screenshots` starts `next start` in mock mode if nothing listens on port 3210, and
writes every main screen in light and dark to `docs/assets/screenshots/`. Where no browser
can be installed, run Playwright from its container image against a server on the host:

```sh
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm start -p 3210 &
root="$(git rev-parse --show-toplevel)"
docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -v "$root:$root" -w "$root/apps/web" mcr.microsoft.com/playwright:v1.66.0-noble \
  node node_modules/@playwright/test/cli.js test --project=screenshots
```

## The history of a project

A project keeps its scans on branches, like commits, and works out what each one changed.
The **History** tab lists them, and from there you compare any two, start and merge branches, tag
a scan or bring an earlier one back. The **Deployments** and **Load** tabs show the parts of the
system and what one action sets off. [See what changed between scans](history.md) explains every
one of these screens.

## Managing scans

Each scan has a number in its project (`Scan #14`) that never changes and is never reused,
even after other scans are deleted. On the project's **History** page every row has a menu
(the `...` button at its end), and the scan workspace has the same menu beside the scan's
name in the header:

- **Rename** gives the scan a display name, shown in the list and the workspace. An empty
  name goes back to `Scan #N`. Editors and maintainers can rename (`scan.update`).
- **Edit files** opens the scan's source files: a file tree on the left and the same code
  editor as the definitions page, with HCL, YAML and INI highlighting. Change a file, add one
  (**New file**, with a path the parsers read, such as `envs/staging.tfvars`) or delete one,
  then **Save as new scan**. The edited files become a new scan, for example `Scan #17`,
  edited from `Scan #12`, that is parsed and estimated like an upload. The original scan is
  not changed, so both results stay, and a click on the new scan's row shows what the edit
  did. Files larger than 1 MiB
  or not UTF-8 text are listed and kept as they are. Reading and editing files needs
  `scan.create` (editors and maintainers), since files can hold values the results do not
  show.
- **Delete** removes the scan with its scenarios, stored results and kept upload, after a
  confirmation. Maintainers and organisation owners and admins can delete any scan; an
  editor can delete the scans they uploaded. Scans edited from it are kept. The project's
  latest figures then come from the newest scan left.

Every rename, revision and delete is written to the audit log (`scan.renamed`,
`scan.revised`, `scan.deleted`).

Files can be edited only while the server still has them. By default a project deletes an
uploaded archive once it is parsed; turn on **Keep uploaded archives after parsing** in the
project settings so that new uploads can be edited later. A scan sent by the agent never has files on the
server, because the agent sends only the parsed result; its page says so and shows the
command to scan again with the agent. Edited files go through the same limits as an upload:
the upload size limit, the safe extractor (no paths outside the archive, no links, only the
file types the parsers read) and the parser's sandbox. Nothing in them is run.

## Run it against a server

In production Caddy serves the web app and routes `/api` to the server on the same origin,
so the session cookie stays first-party. For development, start the server on port 8000
and point the dev server at it:

```sh
cd apps/web
pnpm install --frozen-lockfile
STACKWEIGHT_API_URL=http://localhost:8000 pnpm dev
```

The dev server forwards `/api/*` to `STACKWEIGHT_API_URL`. Open the app at
`http://localhost:3000`, not at an IP address: the session cookies are `Secure`, and
browsers accept those over plain HTTP only on `localhost`.

Set the server's `PUBLIC_BASE_URL` to the web app's address (here
`http://localhost:3000`). The server builds invitation links and single sign-on redirects
from it.

| Variable | Where | Meaning |
| --- | --- | --- |
| `STACKWEIGHT_API_URL` | dev server only | Forward `/api` to a server on another port. |
| `NEXT_PUBLIC_STACKWEIGHT_SSO_LABEL` | build time | Label of the single sign-on button, for example `Company SSO`. Set it when the server has OIDC configured; unset means no button. The server has no endpoint that says whether OIDC is on. |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK` | build time | `1` serves fixture data and calls no server. The container image takes it as the `STACKWEIGHT_MOCK` build argument, `0` by default. |

## Which screens use the API

| Screen | Path | Data |
| --- | --- | --- |
| Sign in, with the single sign-on button and its error messages | `/sign-in` | API |
| Code step (TOTP or a recovery code), after a password or single sign-on | `/sign-in/totp` | API |
| Create a first organisation, or open the first one you belong to | `/` | API |
| Invitation accept, signed in or by creating an account | `/invite/{token}` | API |
| Account: password change, TOTP enrolment and removal, connected terminals, sign out | `/account` | API |
| Organisation switcher and account menu in the header | every signed-in page | API |
| Organisation settings: members, invitations, teams, audit log, general settings | `/{org}/settings` | API |
| Project list and New project | `/{org}/projects` | API. Cards show the latest baseline evaluation: monthly total and range, coverage, top bottleneck and when it was evaluated. A project with no evaluated scan shows "No estimate yet". |
| Project home: latest scans, uploads with progress, agent setup and agent keys | `/{org}/p/{project}` | API |
| History: price or users held after each scan, branches, tags, live mark, New scan | `/{org}/p/{project}/scans` | API (`GET /projects/{id}/history`, `/history/chart`), 50 rows at a time |
| What changed between two scans, branches or tags: price, resources, diagram, code, load | `/{org}/p/{project}/compare?from=&to=` | API (`GET /projects/{id}/changes`, `/changes/code`, `/changes/diagram`). The first answer can be a 202 while the server works it out; the page asks again every second. |
| Branches: start, compare, merge with choices, rename, close, delete | `/{org}/p/{project}/branches` | API (`/projects/{id}/branches`, `POST /projects/{id}/merges`) |
| Deployments: order, copies, clusters and what two of them share | `/{org}/p/{project}/deployments` | API (`GET`/`PUT /projects/{id}/deployments`, with `If-Match`) |
| Request flow: one action through every deployment and cloud | `/{org}/p/{project}/load` | API (`GET /scans/{id}/flow`) |
| Load versions | `/{org}/p/{project}/load/versions` | API (`GET /projects/{id}/load/versions`, `/load/changes`) |
| One resource through all scans | `/{org}/p/{project}/resource?address=` | API (`GET /projects/{id}/resources/history`) |
| Agent: every step in the terminal, what is sent, ways to sign in, keys | `/{org}/p/{project}/agent` | API for the keys and the setting |
| Let a terminal in with a short code | `/activate` | API (`POST /auth/device/lookup`, `/auth/device/decide`) |
| Project settings: access grants, upload retention, discounts and commitments, agent keys and recent changes | `/{org}/p/{project}/settings` | API. Anyone who can read the project sees the settings; only maintainers can change them. |
| Scan workspace: diagram, lenses, inspector, drivers, charts, coverage, scenarios, compare and export | `/{org}/p/{project}/scans/{scan}` | API. Load lenses and charts need a definition set; without one the evaluation prices cost only. |
| Definitions editor | `/{org}/p/{project}/definitions` | API. Opens the project's default set, or the most recently changed one. A project without a set starts empty and the first save creates it. |
| Benchmarks: library with sources, this project's entries, import of pgbench, sysbench, k6 and JMeter output | `/{org}/p/{project}/benchmarks` | API. Read output is checked in the browser first; on save the server reads it again and stores its own entries. |
| Instance administration: price library (pulls, Pull now, coverage, search) and snapshot import | `/admin`, Prices tab (superadmins, from the account menu) | API (`GET /pricing/library`, `GET /pricing/coverage`, `GET /pricing/search`, `POST /pricing/refresh`, `POST /pricing/import`) |
| Price used, under each priced cost line in the Inspector | `/{org}/p/{project}/scans/{scan}` | API (`GET /pricing/rows/{provider}/{sku}`) |
| Instance administration: users and organisations | `/admin`, Users and Organisations tabs | API (`GET /admin/users`, `PATCH /admin/users/{user_id}`, `GET /admin/orgs`) |
| Instance administration: AI explanations (provider, model, key, test prompt) | `/admin`, AI tab | API (`GET`/`PUT /admin/ai`, `POST /admin/ai/models`, `POST /admin/ai/test`) |
| Explain with AI, under the scan workspace's inspector | `/{org}/p/{project}/scans/{scan}` | API (`GET /scans/{id}/ai-status`, `POST /scans/{id}/explain/preview`, `POST /scans/{id}/explain`). Off until an administrator sets up a provider and the organisation turns it on; see [Explain results with AI](ai-explanations.md). |

## Load results in the workspace

The workspace draws the server's load result: utilisation per resource and dimension, with
the benchmark behind each capacity and the derivation trace in the inspector's "why" panel,
bottlenecks in rank order with the driver scale at which each saturates, data flow rates on
edges, the division of work by action, and, for saved scenarios, the sweep once the server
has computed it. Driver values, action rates and the drivers each action reads are read
from the trace. The load flow view draws `load.routing.hops`.

The drivers panel sends driver values, the peak factor and a time profile with the
scenario. A peak factor left unset uses the definition's `peak_factor` driver. The time
profile is flat, or one of the named shapes (evening peak, business hours) sent as 24
hourly multipliers that average 1.0.

## Sessions and CSRF

- `POST /api/v1/auth/login` answers with a session, or with `{mfa_required, mfa_token}`
  when a second factor is on. The token is kept in session storage for the code step and
  removed after it. After single sign-on the server keeps the challenge in its own cookie,
  so the code step sends none.
- Single sign-on failures come back as `/sign-in?sso_error=<code>`. The sign-in page shows
  a sentence for each code the server sends (`invalid_state`, `provider_error`,
  `email_not_verified`, `no_account`).
- The server sets `sw_session` (HttpOnly) and `sw_csrf`. Every unsafe request carries the
  `sw_csrf` value in the `X-CSRF-Token` header.
- `proxy.ts` sends a browser without `sw_session` to sign-in before a signed-in page
  renders. The server checks the session on every request. Any 401 outside the sign-in
  endpoints sends the browser to `/sign-in?next=<page>`, and it comes back after signing
  in. `next` accepts same-site paths only.
- A session started while an organisation requires TOTP and none is set up may only enrol
  one, so the app opens `/account?enrol=1` until that is done.
- Signing out clears every cached answer in the browser.
- Controls follow the `my_permissions` lists the server returns for organisations and
  projects. The server still enforces every check.

## Benchmarks

The benchmarks screen lists the capacity figures the load engine uses, each with its source
document and retrieval date, and marks how the figure was obtained: vendor documented,
measured in public, derived from a formula, or measured by this project. Filter by
provider, dimension, method or text, and open a row for its notes, conditions and formula.

Editors and maintainers import their own runs. Pick the tool, say what was tested (provider,
resource type and an optional attribute such as `instance_class`), the run date, and paste
the output or choose a file:

| Tool | Output to import | Dimensions |
| --- | --- | --- |
| pgbench | Standard output of a built-in script run | `db_write_per_s` and `db_read_per_s` (TPC-B, simple update), `db_read_per_s` (select only) |
| sysbench | Standard output of an OLTP run | `db_read_per_s`, `db_write_per_s` |
| k6 | Summary JSON (`--summary-export` or `handleSummary`) | `api_request_per_s` |
| JMeter | Results file (`.jtl` as CSV) or Summary Report CSV | `api_request_per_s` |

Read output shows the parsed entries first; nothing is stored until you save them. Saved
entries replace library entries for the same configuration and dimension in this project.

## Instance administration

Superadmins see Instance administration in the account menu. The Prices tab is the price
library: what this installation has pulled from each provider and what it holds.

### Prices page

Prices are never bundled with Stackweight. Each installation pulls them from the providers'
official sources: the AWS Price List bulk files, the Azure Retail Prices API and the Google
Cloud Billing Catalog API (with a key in `GCP_PRICING_API_KEY`). The scheduler pulls every
configured provider on `PRICING_REFRESH_CRON` (UTC) and when it first starts.

- **Pulls.** One card per provider: the active snapshot (rows, when it was pulled, its source
  and id, services, disk used, and whether `PRICING_REGIONS` limits the regions), a pull in
  progress, the last failed pull with the reason in plain words, and **Pull now**, which
  queues a pull of that provider on the pricing worker and is disabled while one runs. A pull
  replaces the active prices only when it passes the row count check, so a failed or partial
  download never replaces good prices. The line above the cards gives the next scheduled
  pull in UTC and in your own time. Kept snapshots lists every snapshot kept per provider
  (`PRICING_KEEP_SNAPSHOTS`), newest first. The worker does not report how far a pull has
  got; the page checks again every 10 seconds while one runs.
- **Coverage.** For the active snapshot of a provider: rows per service and per region, and
  the disk the prices take with their indexes. When `PRICING_REGIONS` is set, a warning
  names the regions pulled and any of them that came back empty. Choose a service or region
  to search its prices.
- **Search prices.** Give the provider and a service, a region or a SKU; then narrow by text
  in any attribute (such as `m6i.large` or `NatGateway-Bytes`) and by term. Each row shows
  the SKU, the description and usage type, the price per unit, the tier, the term, the date
  it took effect and the key attributes, with every attribute under All attributes. Results
  come 50 at a time. A search stops after five seconds; on the full AWS table a service and
  region search takes tens of milliseconds and a SKU lookup under one millisecond.
- **Pull with options** pulls several providers at once or skips the row count check, for
  when a large change in a provider's price list is expected. **Import a snapshot file**
  loads prices on an instance without internet access, from a file written by
  `stackweight pricing snapshot` elsewhere.

In a scan workspace, each priced cost line in the Inspector has **Price used**: the SKU, the
price per unit, the snapshot and the day it was pulled. Anyone who can see the scan can open
it; superadmins also get **Open in Prices**, which opens that row in the search.

The Users tab lists every account with its organisations, two-step sign-in and instance role.
Disable signs a person out and blocks sign-in until you enable them again; Make admin and
Remove admin grant and revoke instance administration. Both ask once before they act. The
last enabled superadmin cannot be disabled or demoted, and you cannot disable yourself; the
buttons are greyed out and the server refuses too. The Organisations tab lists every
organisation with its member and project counts.

## Project settings

The project settings page holds, under Estimates and uploads:

- Keep uploaded archives after parsing. Off by default, so the server deletes each archive
  once the stack is parsed. Turn it on to edit the files of new uploads later
  ([Managing scans](#managing-scans)).
- Apply free allowances. On by default: estimates take off the providers' always-free
  monthly allowances (CloudFront's first 1 TB, the first 100 GB of internet egress and so on)
  once each, as their own negative lines. Turn it off when the cloud account already uses
  them for something else. The Inspector's cost summary lists each allowance taken off.
- A discount per provider, as a percentage of list prices. Leave it blank for none. It is
  your own figure (an enterprise or partner discount), shown as an adjustment, not a price
  Stackweight looks up.
- Commitments: savings plans or reserved capacity, each with a provider, a coverage
  percentage, a one or three year term and how it is paid (nothing, part or all up front).
  Leave Saving (%) blank to look the committed rate up in the price list. Fill it in for a
  commitment the price list does not hold, such as an AWS Savings Plan.
- Credits, in dollars a month for each provider: the credit of a new account, or one from a
  startup or support programme. They are taken off last, and never below zero.
- Hours in the month. 730 is the average month; use 672 to 744 to compare with one bill, or
  fewer for a stack that is switched off at night. Usage and storage figures do not change.
- The month of the stack's life to price (1 by default). Buckets, tables and logs that keep
  what users upload hold their starting figure plus that many months of growth, so later
  months cost more. A scenario's own month (`load_inputs.month`) wins.
- Where the users are, as a percentage per place (United States, Europe, India and so on)
  adding up to 100. A CDN prices data out, requests and uploads by the place it serves each
  viewer from. Leave every field blank when the users are near the stack's region. A
  scenario's own `load_inputs.viewers` wins over the project's, and the project's over the
  definition set's `viewers`.

Discounts and commitments apply to the project's estimates as adjustments next to the list
price. Viewers and editors see the values but cannot change them.

The Inspector's cost summary says which month is priced and where the users are, under
"What this price assumes", and lists cheaper ways to pay under "Cheaper ways to pay": a
CloudFront flat-rate plan the usage fits, an S3 gateway endpoint where S3 traffic pays NAT
processing, Valkey instead of Redis OSS, gp3 instead of gp2 volumes, or a version that is still
in standard support, each with what it would save. Those savings are not in the total.

## The definitions script editor

The script view of the definitions screen is [Monaco](https://microsoft.github.io/monaco-editor/),
bundled with the app (`monaco-editor` and `@monaco-editor/react`, no CDN):

- YAML highlighting, and checks of the file's shape as you type with
  [monaco-yaml](https://github.com/remcohaszing/monaco-yaml) against
  `lib/definitions/schema.json`. That schema is generated from the core Pydantic models by
  `uv run stackweight schema export-definitions apps/web/lib/definitions/schema.json`, and a
  core test fails when the checked-in copy is out of date. Hover a key for its description;
  Ctrl+Space lists the keys allowed where the cursor is.
- The server's diagnostics (checked 400 ms after you stop typing) are markers on the lines
  their paths point at, and are listed under the editor as well.
- Its theme follows the app's light and dark themes, on the dark code surface that
  DESIGN.md uses for scripts in both.
- Keyboard: Tab indents. Press Escape, then Tab or Shift+Tab, to move focus out of the
  editor. Ctrl+M (Ctrl+Shift+M on macOS) switches Tab to moving focus until you press it
  again, as in other Monaco editors. Monaco's screen reader mode turns on when the browser
  reports a screen reader.

The editor loads in its own chunk, with its two web workers (the editor worker and the YAML
worker) served from `/_next/static`. Until it has loaded, and wherever it cannot run, the
script is a plain textarea with line numbers and the same underlines: in the unit tests
(jsdom has no web workers), when the chunk fails to load, or when the page's policy refuses
Monaco's styles (below). The plain editor says why when it is not just loading.

## Security headers

`proxy.ts` sets a Content-Security-Policy with a new nonce on every page. Scripts run only
with that nonce (Next.js adds it to its own scripts), inline styles need it too, and the
policy forbids plugins, framing (`frame-ancestors 'none'`) and changing the base URL.

Two pages loosen one directive. Monaco writes its theme and decoration rules into `<style>`
elements it creates while running, and has no way to give them the nonce. So on the
definitions page (`/{org}/p/{project}/definitions`) and a scan's files page
(`/{org}/p/{project}/scans/{scan}/files`) only, `style-src-elem` allows inline `<style>`
elements without the nonce. Scripts still need the nonce there, `style-src` and
`style-src-attr` do not change, and no other page gets it. A browser keeps the policy of the
page it first loaded, so reaching an editor page by a link inside the app would leave
the stricter policy in force: the editor checks whether a `<style>` element is allowed and,
if not, reloads the page once to get the editor page's policy. If styles are still
refused it keeps the plain editor and offers a Reload page button. Pages
are rendered per request for this reason. Over HTTPS, directly or behind a proxy that sets
`X-Forwarded-Proto`, the app also sends `Strict-Transport-Security` and asks the browser to
upgrade insecure requests. Every response carries `X-Content-Type-Options: nosniff`,
`Referrer-Policy: strict-origin-when-cross-origin`, `X-Frame-Options: DENY`,
`Cross-Origin-Opener-Policy: same-origin` and a `Permissions-Policy` that turns off camera,
microphone, location, payment and similar features.

## The API layer

`lib/api/client.ts` is an [openapi-fetch](https://openapi-ts.dev/openapi-fetch/) client
typed by the server's OpenAPI document. Types come from one import site,
`lib/api/paths.ts`, which re-exports `lib/api/schema.d.ts`. That file is generated by
`pnpm gen:api` from `lib/api/openapi.json`, the server's checked-in OpenAPI export, and
`pnpm check:api` (run in CI) fails when it is out of date. Hooks in `lib/api/hooks` call one
`ApiSource` interface (`lib/api/source.ts`), backed by the HTTP source or the mock source,
so no screen calls `fetch` directly.

To check the API layer against a running server, point the live test at it. It signs in
as a superadmin and creates a new organisation on every run, so use a throwaway database:

```sh
STACKWEIGHT_LIVE_API=http://localhost:8000 \
STACKWEIGHT_LIVE_EMAIL=admin@example.com STACKWEIGHT_LIVE_PASSWORD='...' \
pnpm vitest run tests/unit/live-server.test.ts
```

Without `STACKWEIGHT_LIVE_API` the test is skipped, so `pnpm test` needs no server.

## Mock mode

```sh
cd apps/web
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev
```

Sign in with any email and the password `correct horse battery staple`. An email that
starts with `totp@` gets the code step; the code is `246810`. The invitation link
`/invite/inv-mock-token-0001` works. Organisation settings, account settings, project
access, benchmark imports and price refreshes change the fixtures in memory until the page
reloads. The mock user is a superadmin, so Instance administration is in the account menu.

The design direction and tokens are described in `apps/web/DESIGN.md` in the repository.

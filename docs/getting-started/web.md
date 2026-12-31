# Use the web app

The web app shows a stack as a diagram with its load and its monthly cost, lets you try changes
before you make them, and keeps every scan you send. This page starts with a first project, then
explains every screen: what it is for, how to get there and what to do on it. Running the app
from its source, and how it is built, comes at the end.

You need a running server: [Run Stackweight with Docker Compose](../deploy/homelab.md) sets one up
and creates the first administrator. To look around without a server, use [mock mode](#mock-mode).

## Your first project

1. Open the address of your site and sign in. The administrator the server was set up with is
   asked to **Create an organisation** first: give it a name; the slug, the short name in
   addresses, fills itself in. Everybody else joins with an invitation link.
2. Choose **New project**, give it a name and choose **Create project**.
3. On the project's page, under **Upload a stack**, choose a zip of your infrastructure code, up
   to 200 MiB. Nothing in it is run. The page shows how far the scan is: uploaded, extracted,
   parsing, building graph, evaluating.
4. Choose **Open scan 1**. The diagram shows what the scan read, and the bar above it the monthly
   price. Parts that cost by use, such as requests or stored data, have no price yet, so the total
   says it is partial.
5. Say what your users do: choose **Edit definitions** at the foot of the left column, or
   **Load**, then **Describe your load**. Replace the example with your own and choose **Save as
   v1**. [Load definitions](../definitions.md) explains the file. The project is estimated again by
   itself, now with load, bottlenecks and what use costs.
6. Go back to the scan and move the drivers on the left. The diagram, the price and the first
   bottleneck follow.

If every price reads "Unknown", the server has no prices yet. An administrator sees why under
[Prices](#prices).

## Every screen

| Screen | Where it is | What it is for |
| --- | --- | --- |
| [Projects](#projects) | `/{org}/projects`, or the logo | All projects with their price, coverage and first bottleneck. |
| [Overview](#the-overview-of-a-project) | `/{org}/p/{project}` | One project at a glance, an upload box and the agent's commands. |
| [Deployments](history.md#deployments) | `/{org}/p/{project}/deployments` | The parts of the system, their order, copies, and what two of them share. |
| [Request flow](history.md#request-flow) | `/{org}/p/{project}/load`, the **Load** tab | What one action of a user sets off. |
| [Load versions](history.md#load-versions) | `/{org}/p/{project}/load/versions` | Every version of the load definition, and what it did to the price. |
| [Load definition](#the-load-definition) | `/{org}/p/{project}/definitions` | The editor for what your users do. |
| [History](history.md#the-history) | `/{org}/p/{project}/scans` | Every scan, what it changed and what that cost. |
| [Compare](history.md#what-changed) | `/{org}/p/{project}/compare` | What changed between two scans, branches or tags. |
| [Branches](history.md#branches) | `/{org}/p/{project}/branches` | Try something beside `main`, then merge it. |
| [One resource](history.md#one-resource-through-all-scans) | `/{org}/p/{project}/resource?address=` | The price and settings of one resource in every scan. |
| [Scan workspace](#the-scan-workspace) | `/{org}/p/{project}/scans/{scan}` | The diagram, drivers, inspector, scenarios and charts of one scan. |
| [Files of a scan](#managing-scans) | `/{org}/p/{project}/scans/{scan}/files` | Edit the code of an upload and save it as a new scan. |
| [Agent](agent.md) | `/{org}/p/{project}/agent`, a button on the history | The commands for the terminal, the files for a build, agent keys, what is sent and the ways to sign in. |
| [Security map](security-map.md) | `/{org}/p/{project}/security` | What really runs in your cloud, over the code. A tab once it is on. |
| [Alerts](alerts.md) | `/{org}/p/{project}/alerts` | What to watch, who hears of it, and what was sent. |
| [Benchmarks](#benchmarks) | `/{org}/p/{project}/benchmarks` | The capacity figures, and your own test results. |
| [Coverage](#coverage) | `/{org}/p/{project}/coverage` | What the price rests on, what it leaves out, and fields to give your own figures. |
| [Access](#access-and-agent-keys) | `/{org}/p/{project}/access` | Who can use the project, and its agent keys. |
| [Project settings](#project-settings) | `/{org}/p/{project}/settings` | Regions, discounts, commitments, credits, uploads. |
| [Organisation](#the-organisation) | `/{org}/members`, `teams`, `invitations`, `audit`, `settings` | People, teams, invitations, the audit log and the rules. |
| [Account](#your-account) | `/account` | Password, two-step sign-in, connected terminals. |
| [Connect a terminal](history.md#let-a-terminal-in) | `/activate` | Let a machine in with a short code. |
| [Instance administration](#instance-administration) | `/admin` | Prices, users, organisations, the cloud scanner, mail, AI and the instance's audit log. |

The bar at the top is the same everywhere. It has the organisation (its menu switches to another
one), the project, the search box, the light and dark theme, and your account menu. **Search or run
a command**, or Ctrl+K (Cmd+K on a Mac), jumps to any screen, and in a scan to any resource.
Ctrl+Shift+L switches the theme.

Buttons you may not use are not shown, and a settings page you may only read has its fields
greyed out. [Access control](../rbac.md) lists what each role can do.

The pictures on this page come from the app's sample project, so they say "Mock data".

## Projects

![The projects of an organisation with their price, coverage and first bottleneck.](../assets/screenshots/projects-light.png)

Everything in the organisation you have access to. The figures at the top add up all projects.
Each row is a project's baseline at its latest scan: the monthly price with its range, how much of
it is priced, and the resource that fills up first. **At risk** keeps the projects with something
over 90%, **Mine** the ones you were given access to, and the list can be sorted by price,
coverage, latest scan or name. A project without a scan says so.

**New project** is there for owners and admins, and for members when the organisation allows it.
**Upload a stack** opens a project at its upload box.

## The overview of a project

![A project's page: price, hidden costs, coverage and first bottleneck, with its latest scans.](../assets/screenshots/project-home-light.png)

- **Monthly estimate** with its range. When parts have no price it says how many, and **See why**
  opens the coverage page.
- **Hidden costs**: charges the code does not name, such as NAT gateway processing, traffic between
  zones, public addresses and log ingestion.
- **Coverage**: how much is priced, and how many items to review.
- **First bottleneck**: what fills up first at peak, and how full it is.
- **Latest scans**, with **Compare** and **See the history**.
- **Upload a stack** scans a zip onto `main`. To write a message or pick a branch, use
  [New scan](history.md#new-scan) on the history instead.
- **Agent** has the commands to [scan from your terminal](agent.md), and the last time one called.

## The scan workspace

![The scan workspace with the Load lens: drivers, the diagram and the inspector.](../assets/screenshots/workspace-load-light.png)

One scan, with everything known about it. Open it from the overview (**Open scan 3**), or in the
history from the scan's `...` menu (**Open the diagram**).

| Part | What it does |
| --- | --- |
| Bar at the top | The scenario, the view (load, cost and so on), the monthly price with its range, coverage, the first bottleneck, and **Compare**, **Save as scenario** and the exports. |
| **Drivers**, left | What your business does: users, actions per user, the peak. Move a slider and everything follows. |
| Middle | The stack, drawn in one of [six ways](#six-ways-to-draw-the-stack). |
| Inspector, right | The [selected resource](#the-inspector), or the whole stack in plain sentences. |
| Status bar, foot | How many resources there are, how many are free or have no price, the version of the load definition, and **Charts**. |

Pick a resource by clicking it, or type its name into **Jump to a resource** (press `/` to get
there) and press Enter. The arrow keys move from one resource to the next, Enter goes to the
inspector and Escape clears the selection. Groups fold with the button on their frame, and all
zones at once with the button beside the zoom. Free resources are folded into chips such as
`+ 5 free`; click one to open it.

### What if: change something and see

Nothing you change here touches the scan or your infrastructure. Your edits make a draft of the
scenario you have open:

- **Move a driver**, or type its value. Rates are per user per day, or whatever the definition says;
  the line under it is the total per second.
- **peak_factor** is how many times the average the busiest moment is. It moves utilisation and
  bottlenecks, not the price. **Time profile** spreads the load over the day: flat, an evening peak
  or business hours.
- **Another size**: select a resource, open **Attributes** and pick another class, such as another
  instance type.
- **Without it**: switch **Included** off in the inspector to see the stack without that resource.
- **Fill a gap**: open the coverage figure in the bar and enter a value that is missing.

**Discard changes** goes back. **Save as scenario** keeps the draft beside the baseline, for
everybody in the project. It is called "Copy of" and the name of the scenario it came from; the pencil beside
it gives it another. In a saved scenario **Save changes** writes your edits into it, and the bin
deletes it. The baseline itself is never changed. If somebody else saved the same scenario
meanwhile, you choose whose version stays. Viewers can try everything but not save.

**Compare** puts another scenario beside the open one: each resource shows what it costs more or
less, and the [Waterfall](#charts) chart steps from one total to the other. The `...` button at the
end of the bar exports the line items as CSV or the scenario as JSON.

### Lenses

A lens is what the drawing shows. Pick one with the buttons in the bar or the keys 1 to 5.

![The Cost lens: each resource shows its monthly cost, and billable paths between zones are dashed.](../assets/screenshots/workspace-cost-light.png)

| Lens | What it shows |
| --- | --- |
| **Load** (1) | How full each resource on a traffic path is at peak. |
| **Cost** (2) | What each resource costs a month, with billable paths between zones dashed. |
| **Bottlenecks** (3) | What fills up first, in order. |
| **Division** (4) | Which action loads which resource, drawn as flows. |
| **Access** (5) | [Who can reach what](#who-can-reach-what). |

**Combine** above the diagram lays several over each other.

Under the Load lens a resource with a capacity figure shows its utilisation at peak with its band
(under 60%, 60 to 90%, over 90%). One without a capacity figure shows its share of the stack's
traffic instead, for example `15% · 1,500/s`: 15% of all the requests the stack's resources handle,
1,500 per second at average load. A resource no traffic reaches says "no traffic".

### Six ways to draw the stack

The buttons next to the search box choose how the stack is drawn. The choice is remembered in the
browser for each person.

| View | What it draws |
| --- | --- |
| **Network** | Nested frames: provider, region, network, zone, subnet. |
| **Flow** | Request flow only, without frames. |
| **Load flow** | The traffic your load definition sends, from where it enters to where it ends. |
| **Over time** | The load played hour by hour, and what gives in. |
| **Requests** | One request, step by step. |
| **Flat** | A table of the resources with their load and monthly cost. Click a heading to sort. |

![The Flow view: the same stack without frames, laid out by request flow.](../assets/screenshots/workspace-flow-light.png)

#### Load flow

![The Load flow view: drivers on the left, the services the load definition names, and where the traffic ends.](../assets/screenshots/workspace-loadflow-light.png)

Load flow draws the traffic itself. Traffic enters on the left, moves through the services
your load definition names, and ends at storage or outside. Thicker lines carry more
requests.

- **Where traffic enters** (first column) has your drivers, one node each, with the events per second
  their actions add up to and the actions they start. An action is drawn from the rate
  driver it reads (`page_views` per user), or from its count driver when it reads no rate.
- **Processing** columns follow the relations in the load definition hop by hop (load
  balancer, API instances, cache, database, NAT gateway). Each node shows its utilisation at
  peak with its band, or "no cap." when it has no capacity figure, and its share of the
  stack's traffic with its rate (`25% of traffic · 2,500/s`).
- **Where it ends** (last column) holds the outputs: storage, databases and anything outside
  the stack (the internet through a gateway, or a third-party service).
- Line width follows requests per second on a log scale with a floor, so a quiet path stays
  visible. The busiest lines print their rate. A dashed line carries only bytes (logs, for
  example), with no counted request alongside.
- The top three bottlenecks carry their rank. Rank 1, marked "full first", is full before the others when the
  load grows, with every instance its scaling may add.
- What scales has a row of slots, here and in every other map: see [What scales](#what-scales).
- Resources the definition sends no traffic to are listed under "Not on a traffic path", managed
  ones first. Pick one to open it in the inspector.

To follow one driver, pick it under **Trace**, hover its entry, or focus the
entry and press Enter. Only that driver's path stays drawn in full, with its own rate on
each line; everything else recedes. Arrow keys move between entries and resources, Enter on
a resource opens the inspector and Escape clears the trace and the selection. With reduced
motion off, small marks run along the traced lines.

Rates on the lines are averages; utilisation on the nodes is at peak (the peak factor is in
the key). With no load definition, or one that routes nothing to this stack, the view says
so instead of drawing an empty canvas.

#### What scales

![The resource map at 15:42 of a played day: parts that scale have a row of slots, and the bar under the map says that the api servers go from 5 to 6.](../assets/screenshots/scaling-map-light.png)

A part that scales has a row of slots under its name in every view, and the same signs everywhere:

| Sign | Meaning |
| --- | --- |
| Solid slot | An instance that takes requests |
| Grey slot, with a number such as `+6` beside the count | Before you press play: scaling adds it by the peak |
| Slot that fills from the bottom | An instance that starts |
| Dashed slot | An instance that is wanted and has no machine yet |
| Hatched slot that empties | An instance that leaves and finishes its requests first |
| Crossed red slot | An instance that doesn't work |
| Empty outline | Room for one more |
| Heavy line and thin line under the slots | The fewest and the most there can be |
| Two bars at the end | It is at its most |
| Three dots at the end | There is no limit |
| Solid tag with a triangle up, open tag with a triangle down | How many are added, and how many go |

A slot stands for one instance, or for several when there are many. A folded zone or group adds up the slots of
what is inside.

**At rest**, the map shows the peak: the utilisation is the one with the solid and the grey slots together. The
inspector also says what it would be with the count the part starts with, where each rule comes from, and how
requests are divided over the instances and zones.

**Press play** on the bar under the map, or pick a moment on it. Utilisation, rates and slots are then those of
that moment, and the bar says what changes, why, and what the stack costs an hour. **At rest** goes back.

[Autoscaling and load distribution](scaling.md) explains what is behind it.

#### Over time

![The load played hour by hour: what breaks, when, why and what helps.](../assets/screenshots/workspace-overtime-light.png)

Over time plays a load through the scan step by step. Pick a shape (a day, a week, a spike, a
ramp, a launch or steady), change its few numbers, and read what breaks first, when, why, what
would help and what that time costs. Under it is how long each action takes at average load and at
the peak. Everything that scales has a row with its count through the day and a list of its changes, each with
the time, the reason and what it costs an hour. [Load over time](history.md#load-over-time) explains every part
of it.

#### Requests

![One request step by step: the way in, the work and the waiting on a time axis, the bytes, the cost and the rules.](../assets/screenshots/workspace-requests-light.png)

Requests draws what happens inside one action, when the load definition gives it a
[`request`](../definitions.md#requests). The list above the drawing (beside it on a wide screen)
holds every request with its monthly cost, its rate and its time. The drawing shows the chosen one:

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
When no action has a request the view says so, and what to add.

### Who can reach what

![The Access lens: a mark on every resource for who can reach it, and the points worth a look on the right.](../assets/screenshots/outside-access-light.png)

The **Access** lens (key 5) marks every resource with who can reach it, read from the
stack's own rules: the internet, only Cloudflare, only CloudFront, named addresses, or its
own network. A path of the load that a security group or a role would block is drawn as
blocked, and one the rules say nothing about as not known. In the inspector the **Access**
tab lists the rule behind each answer and what the resource's role may do, and who gets in through
[Twingate, Tailscale or a Cloudflare tunnel](private-access.md), and **Whole
stack** sums it up with the points worth a look. The same map is available as
[`stackweight access`](../reference/cli.md#stackweight-access) and in the API.

### What really runs

![The Security lens: what is open in the running cloud, with the problems of a database on the right.](../assets/screenshots/workspace-security-light.png)

The **Security** lens (key 6) is there once the [running cloud was read](security-map.md), which is optional. Every resource
shows whether the internet reaches it now and on which port. A red frame is something open that should not be, an amber one is
worth a look, and what nobody could tell is "not known", never closed. The **Security** tab of the inspector has what to do about
the resource, and each thing between it and the internet with what it lets through.

### Services outside the stack

![Outside services and a hosted database drawn beside the AWS stack that calls them.](../assets/screenshots/outside-network-light.png)

Services the app calls but the code does not declare (a payment API, a hosted database) are
drawn next to the clouds, and clients get a node of their own, so the diagram runs from the
client through every platform to the last service. See
[Map everything outside the stack](outside-services.md).

### The inspector

![The same workspace in the dark theme with the inspector open on db primary.](../assets/screenshots/inspector-dark.png)

The column on the right explains what you are looking at in plain sentences. With a resource
selected, **Selected resource** and **Whole stack** at its top switch between the two, and
picking another resource shows that resource again. Every resource it names is a button that
selects that resource.

A selected resource opens with a few sentences on what and where it is, how busy it gets at
peak, whether it is a bottleneck and what it costs. Under them are five tabs:

| Tab | What it shows |
| --- | --- |
| **Load** | The load at peak for each limit (CPU, connections, requests and so on) against its capacity, and the source of that figure. For the first bottleneck, and anything over 90%, it suggests a bigger class with its load and price difference, or says that none is needed. |
| **Cost** | Each line of its price. **Price used** under a line has the SKU, the price per unit, the snapshot and the day it was pulled. |
| **Access** | Who can reach it, the rules that say so, and the steps of the load checked against them. |
| **Attributes** | Each setting in words ("Instance class", "Multi AZ") and where its value came from: the code, a default, assumed, or unknown. The class can be changed here. The names as the code spells them are under **The raw values**. |
| **Why** | How the load figure was worked out, from the drivers down to the capacity. |

![The inspector summing up the whole stack under the Load view.](../assets/screenshots/inspector-summary-light.png)

With nothing selected, or with **Whole stack**, it sums up the stack for the lens you picked. With
lenses combined it shows one summary for each. **The figures behind this** opens the raw numbers
the sentences come from.

- **Load**: how many requests a second enter the stack at peak and on average, where each
  driver's traffic comes in, the busiest resources with how close each is to its capacity
  ("getting close to its limit", "over its capacity"), and what carries traffic without a
  capacity figure, with the reason.
- **Cost**: the monthly total and its range, the biggest costs with their share, the costs
  that are easy to miss (NAT processing, cross-zone transfer, public addresses), what has
  no price and why, cheaper ways to pay, and what the price assumes. A total with unpriced parts
  reads "at least"; with nothing priced it reads unknown, never $0.
- **Bottlenecks**: what runs out first, on which dimension, and at what multiple of today's
  load it fills up; what would help, including a bigger class with its load at peak and its
  price difference where one is known; and what runs out next.
- **Division**: how cost and traffic split by region, network, subnet, kind of service
  (servers, databases, load balancers) and driver.
- **Access**: what the internet can reach, and the steps of the load the stack's rules block.

The text is worked out from the estimate in the browser, the same way every time. **Explain with
AI**, below it, is optional and off until an administrator turns it on; see
[Explain results with AI](ai-explanations.md).

The diagram keeps every node in place when the estimate changes: moving a driver updates the
meters, costs and the inspector without laying the stack out again, so the zoom, scroll and
selection stay where you left them.

### Charts

![The charts sheet: the division of load, capacity used at peak and the load sweep.](../assets/screenshots/charts-light.png)

**Charts**, at the right of the status bar, opens a sheet of charts over the scenario
as it is edited. Every chart has **Show table** with the same numbers, and a chart with nothing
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
- **Waterfall** steps from one scenario's total to another's when **Compare** is on: the ten
  largest changes each get a step, and the rest are summed in "Other changes".
- **Time of day** is there when the load has a time profile. It shows the actions per second in
  each hour.

### Coverage

![The coverage drawer: how much is priced, what is not and why.](../assets/screenshots/coverage-light.png)

Coverage is the share of the resources that is priced or known to be free. What is missing is never
counted as $0: it is named and left out of the total. There are two ways to it. The **Coverage** tab
of a project shows the latest scan's baseline. The coverage figure in the bar of the scan workspace
opens the same list for the scenario you have open.

Each thing is listed once, the most important first:

- **Usage figures** has one row for each figure that a price needs, such as requests or stored data. A
  figure that nobody gave is worked out from the stack and its load, and the row says how, with the
  lowest and highest to expect and what it adds to the bill. Type your own to use it for every resource
  in the row, or open **One by one** to give a resource its own. Rows without a price come first, then
  the dearest.
- **Values the code leaves open** has the variables and settings that a price or a limit depends on.
  **Blocks a price** marks one that keeps a charge out of the total. The others are priced with what is
  known, or set a limit.
- **Not priced** names what the total leaves out, once for each reason, with where it is in the code.
- **Notes from reading the code** and **Other values the code leaves open** are closed. The second holds
  names, tags, policies and settings of the application. No price and no limit depends on them, so
  they are not in the number of items to review. A secret is never asked for. A folder whose name
  sounds like a test system is among the notes, so that you can
  [mark it as a copy](history.md#test-and-staging-copies).
- **If you apply** shows what your values do to the price before you save anything.

**Apply fills** on the Coverage tab saves them as a new scenario; pick it in the scan to see its
figures. In the workspace they go into your draft. The scan itself stays as it was read. A usage
figure that you know for sure is better given in the
[load definition](../definitions.md#usage-figures), where every later scan uses it too.

## The load definition

![The definitions editor: the script on the left, the form on the right.](../assets/screenshots/definitions-light.png)

The load definition says what your users do and which resource does the work. Without one a project
has prices but no load. Choose **Load**, then **Edit the load** (or **Describe your load** the first
time), or **Edit definitions** in a scan. The editor checks your targets against the latest scan. In a
project without one you can already write and save the file; the first scan uses it.

- **Script** is the file itself, in YAML. Mistakes are underlined and listed under it, and nothing can
  be saved while there are errors. [Load definitions](../definitions.md) explains everything it can
  hold.
- **Drivers**, **Actions**, **Outside services** and **Relations** on the right are a form for the same
  file. You can change values, rates, the sizes and times of a request, prices of outside services and
  the target of a relation there, and add a driver. New actions and relations are written in the
  script.
- **Preview against** your latest scan shows, for one action, what each event causes and where it goes.
- **Save as v2** makes the next version. The project's latest scan is estimated again with it.
  Every version stays: see [Load versions](history.md#load-versions).

To change only the numbers, use [Change the load](history.md#load-versions).

## The history of a project

A project keeps its scans on branches, like commits, and works out what each one changed.
The **History** tab lists them, and from there you compare any two, start and merge branches, tag
a scan or bring an earlier one back. The **Deployments** and **Load** tabs show the parts of the
system and what one action sets off. [See what changed between scans](history.md) explains every
one of these screens.

## Alerts

![The alerts of a project: what is watched, where messages go and what was sent.](../assets/screenshots/alerts-light.png)

The **Alerts** tab watches the price and the load of `main` for you, and sends a message by mail, to Slack or to a
program of your own. Everybody who can see the project can read what was raised; a maintainer sets it up.
[Alerts](alerts.md) goes through it.

## Managing scans

Each scan has a number in its project (`Scan #14`) that never changes and is never reused,
even after other scans are deleted. On the project's **History** page every row has a menu
(the `...` button at its end). Its last three choices are here; the others are in
[What you can do with a scan](history.md#what-you-can-do-with-a-scan). The scan workspace has these
three beside the scan's name at the top:

- **Rename** gives the scan a display name, shown in the list and the workspace. An empty
  name goes back to `Scan #N`. Editors and maintainers can rename (`scan.update`).
- **Edit files** opens the scan's source files: a file tree on the left and the same code
  editor as the definitions page, with HCL, YAML and INI highlighting. Change a file, add one
  (**New file**, with a path the parsers read, such as `envs/staging.tfvars`) or delete one,
  then **Save as new scan**, with a name if you like. The edited files become a new scan, for example
  `Scan #17`, that is parsed and estimated like an upload and becomes the newest one of its branch.
  The original scan is not changed. To see what the edit did, compare the two: tick both rows in the
  history and choose **Compare them**. Files larger than 1 MiB
  or not UTF-8 text are listed and kept as they are. Reading and editing files needs
  `scan.create` (editors and maintainers), since files can hold values the results do not
  show.
- **Delete** removes the scan with its scenarios, stored results and kept upload, after a
  confirmation. Maintainers and organisation owners and admins can delete any scan; an
  editor can delete the scans they uploaded. Scans edited from it are kept. The project's
  latest figures then come from the newest scan left.

Every rename, revision and delete is written to the audit log (`scan.renamed`,
`scan.revised`, `scan.deleted`).

Files can be edited only while the server still has them. By default a project deletes an uploaded
archive once it is parsed; turn on **Keep uploaded archives after parsing** in the project settings so
that new uploads can be edited later. A scan sent by the agent never has files on the server, because
the agent sends only the parsed result; its page says so and shows the command to scan again with the
agent. Edited files go through the same limits as an upload: the upload size limit, the safe extractor
(no paths outside the archive, no links, only the file types the parsers read) and the parser's
sandbox. Nothing in them is run.

## Benchmarks

![The benchmark library with its sources and the import form.](../assets/screenshots/benchmarks-light.png)

The benchmarks screen lists the capacity figures the load engine uses, each with its source
document and retrieval date, and marks how the figure was obtained: vendor documented,
measured in public, derived from a formula, or measured by this project. Filter by
provider, dimension, method or text, and open a row for its notes, conditions and formula.

A limit without a figure is never guessed: the inspector says that there is none, as for the requests a second
of a load balancer, for which AWS publishes no limit. That is when a test of your own helps. Editors and
maintainers import theirs under **Import results**:

1. Pick the tool.
2. Say what was tested: the provider, the resource type (such as `aws_db_instance`), and an optional
   attribute with its value (such as `instance_class` and `db.m6i.large`), and when.
3. Paste the output or choose a file, and choose **Read output**. It shows the entries it found;
   nothing is stored until you choose **Save**.

The entries are then under **This project**, and the next estimate uses them. On the command line,
`stackweight benchmarks import` [does the same](load.md#your-own-measurements) for a folder of your own.

| Tool | Output to import | Dimensions |
| --- | --- | --- |
| pgbench | Standard output of a built-in script run | `db_write_per_s` and `db_read_per_s` (TPC-B, simple update), `db_read_per_s` (select only) |
| sysbench | Standard output of an OLTP run | `db_read_per_s`, `db_write_per_s` |
| k6 | Summary JSON (`--summary-export` or `handleSummary`) | `api_request_per_s` |
| JMeter | Results file (`.jtl` as CSV) or Summary Report CSV | `api_request_per_s` |

Saved entries replace library entries for the same configuration and dimension in this project.

## Access and agent keys

![Who can use a project, and its agent keys.](../assets/screenshots/access-and-agent-keys-light.png)

The **Access** tab says who can use a project. Only maintainers can open it. Organisation owners and
admins are maintainers of every project; everybody else needs a grant. For others the project does
not exist: they get "not found".

- **Add access**: choose a member or a team and a role. A viewer reads, an editor also sends scans
  and changes the load, a maintainer also changes settings and access. Change a role in the list, or
  **Remove** it. The people have to be [members](#the-organisation) first.
- **New key** makes a key for the [agent](agent.md) in CI: a name, how long it works (30, 90, 180 or
  365 days) and what it may do. **Send scans** is enough to push. **Read results** lets CI fail a build
  over a limit, **Manage scans** renames and deletes, **Change the history** starts, merges and tags
  branches, and **Read the cloud** is for the [cloud scanner](../deploy/security-scan.md). The key is shown once, so copy it then. It works on this project only.
- **Revoke** ends a key at once. The list shows when each one was last used.
- People's terminals that may change the project are in the list too. **Stop its changes** takes that right
  away; the terminal goes on sending and reading scans.
- **Recent changes** lists the last changes to the project, with who made them.

## Project settings

The **Settings** tab of a project. Everybody who can see the project can read it; maintainers change it.
A change is saved with **Save settings**, the latest scan is estimated again, and the history gets a row
for it. It holds:

- The name. The slug is part of every address and does not change.
- A default region for each cloud, used when the stack does not say where a resource runs. Leave it
  blank to keep such resources unpriced.
- **Keep uploaded archives after parsing.** Off by default, so the server deletes each archive
  once the stack is parsed. Turn it on to edit the files of new uploads later
  ([Managing scans](#managing-scans)).
- **Apply free allowances.** On by default: estimates take off the providers' always-free
  monthly allowances (CloudFront's first 1 TB, the first 100 GB of internet egress and so on)
  once each, as their own negative lines. Turn it off when the cloud account already uses
  them for something else. The Inspector's cost summary lists each allowance taken off.
- A discount per provider, as a percentage of list prices. Leave it blank for none. It is
  your own figure (an enterprise or partner discount), shown as an adjustment, not a price
  Stackweight looks up.
- Commitments: savings plans or reserved capacity, each with a provider, a coverage
  percentage, a one or three year term and how it is paid (nothing, part or all up front).
  Leave Saving (%) blank to look the committed rate up in the price list. Fill it in for a
  commitment the price list does not hold, such as an AWS Savings Plan. Used (%) is how much of
  the commitment is in use; the idle rest is on the bill as well. Blank means all of it.
- Credits, in dollars a month for each provider: the credit of a new account, or one from a
  startup or support programme. They are taken off last, and never below zero.
- Hours in the month. 730 is the average month; use 672 to 744 to compare with one bill, or
  fewer for a stack that is switched off at night. Usage and storage figures do not change.
- The month of the stack's life to price (1 by default). Buckets, tables and logs that keep
  what users upload hold their starting figure plus the growth up to the middle of that month,
  so later months cost more. A scenario's own month (`load_inputs.month`) wins.
- Where the users are, as a percentage per place (United States, Europe, India and so on)
  adding up to 100. A CDN prices data out, requests and uploads by the place it serves each
  viewer from. Leave every field blank when the users are near the stack's region. A
  scenario's own `load_inputs.viewers` wins over the project's, and the project's over the
  definition set's `viewers`.
- **Delete project**, with everything in it. This cannot be undone.

Discounts and commitments apply to the project's estimates as adjustments next to the list
price.

The Inspector's cost summary says which month is priced and where the users are, under
"What this price assumes", and lists cheaper ways to pay under "Cheaper ways to pay": a
CloudFront flat-rate plan the usage fits, an S3 gateway endpoint where S3 traffic pays NAT
processing, Valkey instead of Redis OSS, gp3 instead of gp2 volumes, or a version that is still
in standard support, each with what it would save. Those savings are not in the total.

## The organisation

An organisation holds projects and people. Its tabs are in the bar at the top when no project is
open. Members see **Projects**, **Members** and **Teams**; the others are for owners and admins.

| Tab | What to do there |
| --- | --- |
| **Members** | See who belongs. Owners and admins add somebody who already has an account, change roles and remove people. |
| **Teams** | Group people, so that a project can be shared with all of them in one grant. |
| **Invitations** | Invite by e-mail address and role. With [mail](../deploy/email.md) on, the person gets an e-mail; without it, copy the link and send it yourself. A link is shown once, works once and expires after 7 days. **Resend** makes a new one, **Withdraw** ends it. |
| **Audit log** | Who changed what, newest first, filtered by person, kind, action, target and time. For owners and admins. |
| **Settings** | The name and the rules below. |

The rules in **Settings**: whether every member needs two-step sign-in, whether members can create
projects, whether people who sign in with single sign-on join as members, and whether members can ask
[AI to explain results](ai-explanations.md). Set a **Display currency**, its rate and the day of the rate,
and the workspace shows the monthly total in it as well, below the US dollars. Every other amount stays in
US dollars.

A new member sees no projects until somebody [gives them access](#access-and-agent-keys). The roles
are explained in [Access control](../rbac.md).

## Your account

**Account and two-step sign-in** in the menu under your initials:

- **Two-step sign-in**: choose **Set up an authenticator app**, add the key to your app, save the
  recovery codes (they are shown once, and each signs you in once if you lose the app) and enter a
  code from the app.
- **Password**: changing it signs you out everywhere else. If you forgot it, the sign-in page says
  what to do: [with mail on](../deploy/email.md#password-resets) it sends a link, otherwise an
  administrator resets it.
- **Connected terminals**: machines that got in with `stackweight login`. **Disconnect** ends one. It
  says when a terminal [may change projects](sign-in.md#let-a-terminal-change-projects).

## Instance administration

![Instance administration: the price library with each provider's pull, coverage and search.](../assets/screenshots/admin-dark.png)

For superadmins, in the account menu. It is about the whole installation, not one organisation.

| Tab | What it is for |
| --- | --- |
| **Prices** | What this installation has pulled from each provider, and pulling or importing more. |
| **Users** | Every account, with its organisations, two-step sign-in and instance role. |
| **Organisations** | Every organisation with its members and projects. |
| **Mail** | Whether e-mail is set up, and **Send test email**. It is configured on the server: [Email](../deploy/email.md). |
| **AI** | The provider, model and key for [AI explanations](../deploy/ai-explanations.md), and a test prompt. |
| **Scanner** | The key with which one [cloud scanner](../deploy/security-scan.md) reads the clouds of all projects that have a sign-in on their **Security** tab. |
| **Audit log** | Administration, sign-ins, mail and price pulls. Each organisation has its own log for the rest. |

### Prices

Prices are never bundled with Stackweight. Each installation pulls them from the providers' official
sources: the AWS Price List bulk files, the Azure Retail Prices API and the Google Cloud Billing
Catalog API (with a key in `GCP_PRICING_API_KEY`). Cloudflare, Vercel, Netlify, Supabase, Neon,
MongoDB Atlas, Upstash, Twingate and Tailscale publish no price list, so their pricing pages are read. The scheduler pulls
every configured provider on `PRICING_REFRESH_CRON` (UTC) and when it first starts.

- **Pulls.** One card per cloud, and a table for the platforms: the active snapshot (rows, when it was
  pulled, its source and id, services, disk used, and whether `PRICING_REGIONS` limits the regions), a
  pull in progress, the last failed pull with the reason in plain words, and **Pull now**, which
  queues a pull of that provider on the pricing worker and is disabled while one runs. A pull replaces
  the active prices only when it passes the row count check, so a failed or partial download never
  replaces good prices. The line above the cards gives the next scheduled pull in UTC and in your own
  time. Kept snapshots lists every snapshot kept per provider (`PRICING_KEEP_SNAPSHOTS`), newest
  first. The worker does not report how far a pull has got; the page checks again every 10 seconds
  while one runs.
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
  `stackweight prices fetch` elsewhere (`.jsonl.gz`). The pricing worker reads it in the
  background; the card shows the new snapshot when it is done.

In a scan workspace, each priced cost line in the Inspector has **Price used**: the SKU, the
price per unit, the snapshot and the day it was pulled. Anyone who can see the scan can open
it; superadmins also get **Open in Prices**, which opens that row in the search.

### Users

**Disable** signs a person out and blocks sign-in until you enable them again; **Make admin** and
**Remove admin** grant and revoke instance administration. Both ask once before they act. The
last enabled superadmin cannot be disabled or demoted, and you cannot disable yourself; the
buttons are greyed out and the server refuses too.

## When something goes wrong

| What you see | What to do |
| --- | --- |
| Prices read "Unknown", or everything is unpriced | The server has no price list for that provider or region. An administrator looks at [Prices](#prices): a failed pull says why. |
| "Partial: 14 items not priced" | Open [Coverage](#coverage). Most often a usage figure is missing, which a [load definition](#the-load-definition) gives. |
| "None assessable" or "Not known" as the first bottleneck, or no load on the diagram | The project has no load definition, or it reaches no resource with a known limit. |
| A limit in the inspector has no figure | None is published for it, or none is known. Nothing is guessed. Import a test of your own under [Benchmarks](#benchmarks). |
| A scan was not read | The history says why on its row. Fix the file and send it again. |
| **Edit files** says the server has no files | Uploads are deleted after parsing unless the project keeps them. See [Managing scans](#managing-scans). |
| "Could not load the project" | It does not exist, or nobody gave you access. Ask a maintainer. |
| A price did not follow a change of the settings or the load at once | It is worked out in the background. Load the page again after a few seconds. |

## Run it from the source

The rest of this page is for people who run or change the app itself.

### Run it against a server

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

### Load results in the workspace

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

### Sessions and CSRF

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

### The definitions script editor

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
- Its theme follows the app's light and dark themes.
- Keyboard: Tab indents. Press Escape, then Tab or Shift+Tab, to move focus out of the
  editor. Ctrl+M (Ctrl+Shift+M on macOS) switches Tab to moving focus until you press it
  again, as in other Monaco editors. Monaco's screen reader mode turns on when the browser
  reports a screen reader.

The editor loads in its own chunk, with its two web workers (the editor worker and the YAML
worker) served from `/_next/static`. Until it has loaded, and wherever it cannot run, the
script is a plain textarea with line numbers and the same underlines: in the unit tests
(jsdom has no web workers), when the chunk fails to load, or when the page's policy refuses
Monaco's styles (below). The plain editor says why when it is not just loading.

### Security headers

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

### The API layer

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

### Mock mode

```sh
cd apps/web
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev
```

Sign in with any email and the password `correct horse battery staple`. An email that starts with
`totp@` gets the code step; the code is `246810`. The invitation link `/invite/inv-mock-token-0001`
works. Organisation settings, account settings, project access, benchmark imports and price refreshes
change the fixtures in memory until the page reloads. The mock user is a superadmin, so Instance
administration is in the account menu. Nothing is parsed or priced in mock mode: every figure comes
from a small model of the sample stack.

The design direction and tokens are described in `apps/web/DESIGN.md` in the repository.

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
  -v "$root:$root" -w "$root/apps/web" mcr.microsoft.com/playwright:v1.66.1-noble \
  node node_modules/@playwright/test/cli.js test --project=screenshots
```

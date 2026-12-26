# See what changed between scans

Every scan is a version of your infrastructure. Stackweight keeps them in order, like commits
in git, and works out what each one changed, what that did to the price, and how many users
the system can hold afterwards. You can try something on a branch, compare any two versions,
and bring an earlier one back.

Nothing here touches your real infrastructure. A merge, a restore or a delete only changes
what Stackweight has stored.

All of it is under three tabs of a project:

| Tab | What it answers |
| --- | --- |
| **Deployments** | What is the whole system made of, and what does each part cost? |
| **Load** | What does one thing a user does set off, and how did the load definition change? |
| **History** | What did each scan change? Here are also **Compare**, **Branches** and one resource's past. |

**Agent**, a button on the history, has the commands to send scans from your terminal, the files for a build
and the agent keys. The **Alerts** tab [sends a message](alerts.md) when the price or the load moves too far.
[Use the web app](web.md) explains the other screens.

## In five minutes

1. Open a project and choose **History**, then **New scan**. Drop a zip of your repository
   and say in a few words what is in it. Choose **Scan and save**.
2. Change something in your code, such as an instance class.
3. Choose **New scan** again, drop the new zip and say what you changed. Leave it on `main`.
4. When it is done, the dialog says what moved the price. **See what changed** opens the whole
   comparison, and **Throw it away** deletes the scan again.

To see load as well as price, [say what your users do](web.md#the-load-definition).

## The history

![The history: a line of prices over the scans, and one row for each scan.](../assets/screenshots/history-light.png)

The line at the top shows the monthly price after each scan, or with **Load** how many users the
system can hold. The solid line is `main`. Branches are dashed. Point at a dot, or move to it with the
Tab key, to read it. Click it to see what that scan changed. A mark between two scans is a change
without new code: `L` the load definition, `$` the provider's prices, `D` the project's settings, `?`
an update of Stackweight, which may price something for the first time.

Each row is a scan:

- its message, its tags, its branch when it is the newest there, and the deployments it added,
  removed or moved to another framework;
- what moved the price the most;
- its number, the short id of its content, who sent it, how and when, how many users it holds
  and what has no price;
- how many resources it added (`+`), changed (`~`) and removed (`−`);
- its price a month and the difference to the scan before it. It is the price at the time of the scan,
  with the load definition of that time. What moved it later is in the rows above it.

The lines on the left show how the scans belong together. A line that bends away is a branch.
A ring where two lines meet is a merge.

**Price and load changes** shows or hides the rows in between. These are the times when the
price moved although nobody changed the code: the provider's prices, your load definition, the
project's settings, or an update of Stackweight. The list next to the switch shows one branch only.
Each row says only what it did itself, so the rows add up to the newest price. Without the rows in
between, a scan shows the whole difference to the scan before it.

Red is a higher price or a limit that is passed. Green is a lower price. What was added,
changed or removed has a black and white mark, never a colour.

A part without a known price is named and left out of the total. It is never counted as $0.

### What you can do with a scan

The `...` button at the end of a row holds:

| Choice | What it does |
| --- | --- |
| **Open the diagram** | The scan's own page, with the drivers, the diagram and the inspector. |
| **What changed in this scan** | Compares it with the scan before it. The first scan has none. |
| **Compare with live** | Compares it with the scan marked as live. |
| **Bring this version back** | Makes a new scan with the same content on the branch you choose. It shows first what that does to the price. Nothing is deleted. |
| **Start a branch here** | A new branch that begins at this scan. |
| **Tags** | Names such as `v2.1` for a scan. Using a name again moves it. In an address you can use the name in place of the scan: `compare?from=v2.1&to=main`. |
| **Mark as live** | Says that this is what runs now. Only maintainers can do it. **Take the live mark off** undoes it. |
| **Rename**, **Edit files**, **Delete** | See [Managing scans](web.md#managing-scans). |

### Compare any two scans

Tick the box at the end of two rows and choose **Compare them**. A third tick replaces the
older of the two. The **Compare** button at the top starts with the live scan and the newest
one.

## New scan

**New scan** has two ways:

- **Upload a zip.** Drop a zip of the repository, with every folder that belongs to the system
  in it. Stackweight finds the frameworks by itself: Terraform, Ansible, CloudFormation, CDK,
  ARM, Bicep and Kubernetes. Say what you changed and pick the branch. Under **Save it as**
  choose **The next scan on main** (or on another branch), or **A new start**, a history of its own
  that is compared with nothing.
- **From your terminal.** The commands to run in the repository. The scan then happens on your
  machine and the code stays there. See
  [Scan from your terminal](agent.md).

![The agent page: every step in the terminal, what is sent and the ways to sign in.](../assets/screenshots/agent-light.png)

When you rewrite a deployment in another framework, for example Terraform as CDK, put the scan on a
[branch](#branches). Compare the two, and merge when you are happy with it.

Each zip has to hold the whole system. A deployment that is missing from it counts as removed.

## What changed

![What changed between two scans: every step from the old price to the new one.](../assets/screenshots/compare-price-light.png)

Pick any two sides at the top: a scan, or a branch, which stands for its newest scan. The button
between them swaps them. The address of the page holds your choice, so you can send it to somebody.

**Same prices and load** works both sides out with today's prices and today's load definition.
Then only the code makes a difference. Leave it off to see what really happened.

The sentence under the two prices names the largest rise and the largest saving among the edits,
what was priced for the first time, and how many users the system holds. Under it are the number of
edits, what breaks first, how much is priced on both sides, and what still has no price. Five tabs
show the details.

### Price

One row for each thing that moved the price, from the old total to the new one. The rows always
add up to the difference. They are in groups:

| Group | Meaning |
| --- | --- |
| **Edited in the code** | Somebody added, removed or changed it. |
| **Moved because of those edits** | Nobody edited it, but it is used more or less now. It says which edit caused it. |
| **Load definition** | You changed what your users do. |
| **Provider prices** | The same resource, with a new price list. |
| **Priced for the first time** | It had no price before. This is no new spending: the older total was missing it. |

Each row says which setting changed, from what to what. Where it is in the code is on the **Resources**
and **Code** tabs.

### Resources

Every resource that was added, changed, moved or removed, with its price on both sides and the
settings that differ, each with its file and line. What stayed the same is folded away at the end.
Click a name to see that resource's whole past.

### Diagram

![Both versions in one diagram, with a mark on everything that was added, changed or removed.](../assets/screenshots/compare-diagram-light.png)

Both versions in one drawing. A black frame is new, a dashed one is gone, and a half filled mark
is changed. A small arrow marks what nobody edited but moved because of an edit. **Before** and
**After** show one side alone. Drag to move, use the buttons in the
corner to zoom, and pick a resource to see its whole past.

### Code

The lines that changed, each with what it did to the price. **Black and white** marks them with a
plus or a minus. **Git green and red** uses the colours you know from git.

When no code was kept, the lines are rebuilt from the settings that the scan holds, and the page
says so. A maintainer can keep uploaded files in the project's settings, and allow the agent to send
the code files on the **Agent** page under **What a push sends**.

### Load

![How many users each version holds, and which correction helped how much.](../assets/screenshots/compare-load-light.png)

This tab needs a [load definition](load.md). Choose a scenario at the top if you have several.
It shows:

- how many users the old and the new version hold, and how many the scenario asks for;
- which part breaks first on both sides;
- **Where the load sits**, a map: where in the system the load was too high, and where a correction
  went in. Thicker lines carry more requests at the peak;
- **Corrections, in order**: one after the other, with the part that was the fullest after each one
  and what it costs;
- the load through the day against each limit, when the load definition has a
  [`time_profile`](../definitions.md);
- **Every part that has a limit**, before and after.

## Branches

![Branches with their price against main, and buttons to compare and merge.](../assets/screenshots/branches-light.png)

**History**, then **Branches**. Each branch shows its deployments and frameworks, how many scans
it is ahead of or behind `main`, its price against `main` and how many users it holds.

Use a branch to change the framework of a deployment, so that `main` keeps its own until you merge. To
add another deployment you don't need one: CloudFormation next to Terraform on `main` is fine. For
everything else it is up to you.

- **New branch** asks for a name and the scan to start from. Names follow git's rules.
- **Compare with main** opens the comparison. At the bottom of the list you can compare any two
  branches.
- **Merge**, in the `...` menu, makes a new scan with both. When both branches changed the same
  deployment or the load definition, choose which one stays. Once everything has an answer it shows
  what the merge does to the price, and **Merge into main** works. The branch then says in which scan
  it was merged.
- **Rename**, **Close** and **Open again** do what they say. A closed branch takes no scans.
- **Delete** takes only the branch away. Its scans stay in the project. If no other branch has
  them, the dialog tells you before it goes on.

`main` is protected: it can't be closed or deleted.

## Deployments

![The deployments of a system, each with its framework, cloud and price.](../assets/screenshots/deployments-light.png)

This page answers what the whole system is made of and what each part costs.

A deployment is a part of your system that is deployed by itself: a Terraform folder, a
CloudFormation stack, a set of Kubernetes manifests. A system can have any number of them, in
different frameworks and on different clouds. One scan reads all of them together and adds them up
as one system. Nothing has to be set up: each folder with its own framework becomes one.
**Add a deployment** says how to bring in another: put its folder in the next scan.

The page shows them in the order in which they are deployed, with the price of each, where it runs
and what it takes from the others. **Between clouds** shows the data that goes from one cloud to
another, how long the way takes and what the clouds charge for it. That row, and one for what all
deployments share, such as free allowances, have a price of their own, so the rows add up to the price
of the whole system. If the order is wrong, move a deployment with **Deployed earlier** and
**Deployed later** in its `...` menu.

After a change on this page the prices are worked out again in the background. Load the page again after
a few seconds to see them.

Kubernetes has a different name at each provider: EKS on AWS, AKS on Azure, GKE on Google Cloud.
Stackweight tells which one it is from the cluster in your code. When the manifests are on their own,
say it in the `...` menu under **Runs on**. You can also choose a cluster you run yourself. The
pods get a price when the cluster is in your code: see [Estimate Kubernetes](kubernetes.md).

### Test and staging copies

A staging system is a copy of the live one, not a part of it. Choose **It's a test or staging copy**
in the `...` menu. The copy then has a total of its own and is not added to the live total. Say there
too which deployment it is a copy of. Stackweight never makes that choice for you, but the
[coverage](web.md#coverage) page points out a folder that is called staging, test, dev or the like.

### The same thing in two deployments

Sometimes two deployments declare the same bucket or queue. **Where they overlap** lists them.
Stackweight counts such a thing once and says in which deployment. Until somebody chooses, that is the
first one that declares it. Choose another owner there, such as **reports owns it**, or **Two things**
if they really are two. **It is one thing after all** takes that back. Your answer is remembered for
every later scan.

Changing these settings needs the maintainer role. If somebody else changed them while you had the page
open, nothing is overwritten: load the page again and repeat your change.

## Request flow

![One action followed through every deployment and cloud, with sliders for its numbers.](../assets/screenshots/request-flow-light.png)

The **Load** tab follows one thing a user does, such as sharing a photo, through everything it sets
off. Each row is a call: how often it happens, how full that part gets, whether somebody waits for it
and what it costs a month. It goes across deployments and clouds, with the delay between them.

Choose the action at the top. The sentences under the sliders say whether everything holds, what is over its
limit or closest to it, and how long whoever starts it waits, also at the peak. A call with "nobody waits for it" runs in the background.

Move a slider to try another number: how often it happens, or a number behind it, such as how many users
there are. Everything after it moves too. Nothing is saved, and **Reset the numbers** goes back.

A price reads "at least" when a part of the way has none. The page needs a load definition with
actions. [Load definitions](../definitions.md) explains how one action hands work to another.

## Load versions

![Load versions, and how much of a price change came from the code and how much from the load.](../assets/screenshots/load-versions-light.png)

**Load**, then **Load versions**. Every time you save the load definition it becomes a new version,
with who changed it, when, what they wrote about it and what it did to the price. Each scan remembers
the version it was worked out with.

- **Was it the code or the load?** appears once `main` has two scans. It splits the difference between
  two scans into what the code did, what the load did, what the provider's prices did and what was
  priced for the first time.
- **Change the load** changes the numbers in a small form, with a message, and saves the next version.
  **Open the full editor** opens the definition itself.
- **Use again** saves an earlier version as the newest one. Nothing is lost.
- **Compare two versions** shows the lines that differ, and what the change does to the newest scan.

## One resource through all scans

Click a resource in a comparison or in the request flow. The page answers how it came to cost what it
costs: its price in each scan, who set each value last and in which scan, and every change to its price
with the reason, the file and the line. A price pull or a new load version that moved its price is on
the list too, marked `$` or `L`. A resource keeps its past when a second folder joins the project or
when it moves to another file, module or framework. Choose a branch at the top.

## Load over time

![The load played hour by hour in a scan: what breaks, when, why and what helps.](../assets/screenshots/workspace-overtime-light.png)

Open a scan and choose **Over time** above the diagram. Then choose how your load changes:

| Shape | What it does |
| --- | --- |
| **As defined** | Uses the `load_profile` of your load definition. When it has none, the button says **Not over time**. |
| **A day** | Quiet at night, busy at its peak hour. |
| **A week** | Seven of those days. |
| **A spike** | Up fast, stays for a while, comes back. |
| **A ramp** | Grows from one level to another and stays there. |
| **A launch** | Jumps up, then fades. |
| **Steady** | The same all the time. |

Each shape has two or three numbers you can change. Stackweight plays the load through the scan step
by step: servers start and stop, queues fill and drain, burst credits run out. You then see:

- whether it holds, or when it breaks and why;
- how many requests fail and how slow the slowest answers get;
- a chart of what is asked for, and how full the part you pick gets;
- **What gives in, and why**: each problem in the order in which it happens, with a number that you
  find again on the chart, and what would help. Each fix was tried by playing the whole time again
  with it;
- what that time costs, hour by hour;
- the assumptions behind it, and the limits that could not be judged;
- how long the answers take, at average load and at the peak.

For example, a spike to 20 times the average on two small servers reads "It breaks 30 min in", names
the CPU of those servers, says how many requests fail, and offers "run 10 instances instead of 2. Then
it holds." with what that costs a month.

Choose **Save as scenario** to keep the shape with the scan. More about the model is in
[Load over time](load.md#load-over-time).

## Let a terminal in

`stackweight login` on a machine without a browser shows a short code. Open `/activate` on your
Stackweight site, on any device, and type the code. The page shows what the terminal calls itself, where
it asks from and when. Choose **Allow** only if you started it yourself. If you use two-step sign-in, it
asks for that code too. [Sign in from a terminal](sign-in.md) has the whole story.

The page never fills the code in from a link. If somebody sends you a link that seems to do that, don't
use it.

**Account**, then **Connected terminals**, lists the terminals that can still get in as you.
**Disconnect** ends one at once.

## Who may do what

| Role | What it can do here |
| --- | --- |
| Viewer | See everything, compare anything, try numbers in the request flow. |
| Editor | Also send scans, make and merge branches, set tags, bring versions back, change the load. |
| Maintainer | Also mark a scan as live, rename `main`, change the deployment settings and allow code files. |

Buttons you can't use are not shown. Deleting a scan is for maintainers, and for an editor who sent it
themselves. More is in [Access control](../rbac.md).

## When something looks odd

- **"Working out what changed".** Each change is priced by itself, which takes a moment the first time.
  The page goes on by itself, and the answer is kept.
- **A row stands for several edits.** There were too many edits to price one by one. The total is still
  exact.
- **The Load tab of a comparison is empty.** The project has no load definition, or it reaches no part
  with a known limit. Start with [Load definitions](../definitions.md).
- **A scan was not read.** The row says why. Fix the file and send it again.
- **"isn't a scan or a branch of this project any more".** The link is older than a rename or a delete.
  Choose another side.

# Look at the running cloud

Everything else in Stackweight works from your code alone. This step is optional and comes after a
deployment: it looks at what really runs, and lays it over the map from your code.

!!! note "An early version"
    It is new in 1.1.0, off until you use it, and has not run on a real account of ours yet: check a problem before you act on it.
    [What it does not do yet](#what-it-does-not-do-yet) says what is missing.

You see

- what the internet reaches, and which setting closes the rest,
- where the running cloud differs from the code, such as a port that somebody opened by hand,
- which security findings hold, on which resource of your code.

[cloudg](https://github.com/morpheuslord/cloudg), an open-source program of its own, reads the account.
Stackweight never signs in to your cloud.

## Read the account

Install cloudg and sign in to your cloud the way you usually do. cloudg only reads; on AWS a role with
the managed policies `SecurityAudit` and `ViewOnlyAccess` will do.

```bash
pipx install "cloudg[all]"
stackweight security path/to/stack --run
```

`--run` reads the clouds and regions that the code uses. Name others with `--regions`, and pick the account with
`--profile`, `--subscription` or `--project-id`.

If you use cloudg already, give the folder with its reports instead:

```bash
stackweight security path/to/stack --cloud cloudg-reports
```

Give the Terraform state as well when you have it. Every running resource is then matched for certain, and the map can say
whether somebody changed the cloud by hand or the code is only not applied yet. From the state, only identifiers, the
settings that the map compares, firewall rules and the names of policies are read.

```bash
terraform state pull > state.json
stackweight security path/to/stack --cloud cloudg-reports --state state.json
```

## Read the result

The repository has a small shop to try it on, in which somebody changed things by hand:

```bash
uv run stackweight security packages/core/tests/fixtures/security/shop \
  --cloud packages/core/tests/fixtures/security/shop/changed
```

```text
  19 of 20 resources found running, 4 open to the internet, 4 to fix now, 1 to fix soon, 3 to look at

Fix now:
  aws_db_instance.main is open to the internet on port 5432.
      aws_security_group.db lets in anyone on port 5432, and the code does not.
      aws_db_instance.main holds data.
      Fix: Take the rule for anyone on port 5432 out of aws_security_group.db. aws_instance.api (2 of them) still get in.
...
Look at it:
  aws_instance.api[0] runs with instance_type m5.4xlarge. The code says t3.medium.
      Fix: Apply the code again, or write m5.4xlarge in the code.
...
```

Everything that comes from one change is one problem. In the shop, 8 changes by hand show up as 12 differences, 7 findings and
several ways in, and are 8 problems. `--all` lists the single lines as well.

There is no score. What to do about a problem comes from the answers to four questions, and the answers are shown with it:

| | Holds data, or gives full rights | Anything else |
| --- | --- | --- |
| Open to the internet, and not in the code | Fix now | Fix soon |
| Open to the internet, as the code says | Fix soon, if the port is one for administrators or databases | Fine |
| Open to named addresses only, and not in the code | Fix soon | Look at it |
| Not known, because something was not read | Look at it | Look at it |
| Closed by something else on the way | Fine, and the map says by what | Fine |

Before you take a rule out, the map says who of your own stack comes through it. In the shop, the API servers have a rule of
their own, so they still get in. Where the open rule is the only one that lets a service in, that is what the map says, and
the fix starts with a rule for that service. It knows the services whose settings name the resource, the load balancers that
send to it, and those that the code lets in. A person who signs in from an office is not in the code, and so not in this list.

Two more lines help you decide. In the web app, an open resource says what it costs a month and how many requests a second it
carries in the estimate, so that closing it is no surprise. And when Twingate, Tailscale or a Cloudflare tunnel in your code
leads to it already, the fix names that [private way in](private-access.md), because the open port may not be needed then.

With a Terraform state, each problem also says where it comes from:

| Code and state | State and cloud | What it means |
| --- | --- | --- |
| The same | Different | Somebody changed it by hand, or another tool did |
| Different | The same | The code was changed and is not applied yet. That is no problem by itself |
| Different | Different | Both changed. When code and cloud are the same, the state is old, and the map says so |

Machines that a scaling group or a cluster starts by itself, and minor versions that the provider installs, are no
differences. Neither is what the code tells Terraform to leave alone (`ignore_changes`): the map only says how many there are. A
firewall rule that lets in anyone is shown all the same.

### Is it really open?

A firewall rule for every address does not make a machine reachable by itself. On AWS, Stackweight calls a resource open
only when the same port gets through everything in its way:

| What has to be open | It is closed when |
| --- | --- |
| Address | the resource has no public address |
| Route | its subnet has no route to an internet gateway |
| Network rules | the network ACL of its subnet stops the port, or the replies |
| Firewall | no security group lets the internet in. Two rules for half of all addresses each count as the internet, and so does a prefix list that adds up to that. A list that cloudg can't read leaves the answer open |
| Listener | it is a load balancer that does not listen on the port |

One of them that is closed is enough, and the result names it. Two more things can be on the way. **Block Public Access** of a
network closes everything behind its internet gateway, except where an exclusion lets it in. A **web firewall** in front that
blocks whatever it does not know leaves the answer at "not known", because who gets in is in its rules; one that lets
everything else through closes nothing, and the map says that it is there.

Services without a network of their own depend on who their policy lets in: buckets, queues, topics, functions, image
repositories, OpenSearch domains with a public address and REST APIs. The map reads what the policy says to a stranger,
condition by condition. "Only from this organization" lets no stranger in, "only over HTTPS" stops nobody, a refusal wins over
what lets them in, and a condition that the map does not know leaves the answer open. For a bucket the access list and Block
Public Access count too.

!!! note "This needs cloudg 1.1.0 or newer"

    The [scanner's container](../deploy/security-scan.md) has it. cloudg 1.0.2 writes down only "open" or "not open" for a policy, and nothing about Block Public Access, IPv6 addresses, the
    listeners of classic load balancers, the firewalls of databases and queues on Azure, and the order of firewall policies on
    Google Cloud. Everything else works with it. The map then says at the end that an older cloudg read the account and what it
    knows less of, uses cloudg's own mark for buckets, queues and functions, and shows the rest as "not known, because only
    cloudg 1.1.0 or newer writes it down".

Azure and Google Cloud work the same way, with their own rules:

| | Azure | Google Cloud |
| --- | --- | --- |
| Address | a public address on one of its network cards, or a load balancer in front that has one | an external address, or a load balancer in front that passes packets on |
| Route | the route table of its subnet does not drop the replies | its network has a route to the internet, for the tags it has |
| Firewall | the security groups of the subnet and of the network card both let the port in, by priority. Rules for an application security group or for one address count only for the machines they name | the firewall rules of the network that are for its tags or its service account, by priority; a deny wins over an allow with the same one. Firewall policies of the organization and its folders come before them, and the policy of the network after or before them, as the network says |
| No firewall at all | a Standard address lets nobody in, a Basic one everybody | nobody gets in |
| Services | the switch for the public address and the service's own list: SQL, PostgreSQL, MySQL, Redis, storage, Key Vault, Cosmos DB, Service Bus, Event Hubs, web apps, container apps, AKS | the same for Cloud SQL, Cloud Run, GKE and buckets |

A service that asks for a sign-in after that still counts as open: the question is who can knock.

### Does an attacker's way hold?

cloudg lists ways that an attacker could take, from the internet over a machine or a role to your data. On AWS the map checks
each of them step by step, and one step that is closed closes the whole way:

- **The way in**: whether the internet reaches the first resource, as above. When cloudg names only the firewalls, the map looks
  at what runs behind the first one.
- **From one resource to the next**: whether a security group lets the first one in, by its group or its address, and whether
  the network rules of both subnets let the request and the reply through.
- **A right that has a condition**, or that a permission boundary may take away: the way stays "not settled".

What was not read never closes a way. That a role may do something is what cloudg says; the map does not work it out again.

[Benchmarks](../benchmarks/security-map.md) has 138 cases with known answers, and how often the map was right about them.

Other parts of the result:

- **Nobody knows whether the internet reaches it**: something in the way could not be read, for example because the role may
  not list route tables. This is never shown as closed.
- **Said by cloudg, but not so**: a finding or a path that these facts do not bear out, with the reason. It is not counted.
- **Not looked at**: what cloudg did not read, and what that leaves open.

## Ask the logs as well

Settings say what could reach a resource. Logs say what did. With `--logs`, the map also shows on AWS who made a change and
when, and whether anybody on the internet used what is open:

```bash
pipx install "gva-analyzer[aws] @ git+https://github.com/morpheuslord/GPT_Vuln-analyzer"
stackweight security . --run --logs s3://my-logs/AWSLogs --logs-days 7
```

```text
  aws_instance.api[0] is open to the internet on port 22.
      user/lee did it on 27 Dec 2026, 21:20 UTC, says CloudTrail.
      It was used: 40 connections from 40 addresses on the internet got to aws_instance.api[0] on port 22, the last on 28 Dec 2026, 15:46 UTC.
```

[GVA](https://github.com/morpheuslord/GPT_Vuln-analyzer), an open-source program of its own, reads the files, from a folder or a
bucket. Three kinds count: VPC flow logs, the logs of an Application Load Balancer, and CloudTrail. GVA signs in with your usual
AWS profile and needs to list and get objects in that bucket, nothing more.

How logs count:

- **A connection that was let in proves that the way was open then.** When it was in the last day, it settles an answer that was
  not known. On something that is closed now, it is shown as a contradiction, with the time.
- **Nobody seen proves nothing.** A way that nobody used stays open on the map, and the map says from when to when the logs go.
- **A door that somebody used is more pressing.** When somebody on the internet got in on a port that was opened besides the code,
  or on one for administrators and databases, "fix soon" becomes "fix now" and "look at it" becomes "fix soon". It never goes
  the other way: a door that nobody used is as open as before.
- **What was refused is no change.** A call that AWS turned down is left out, and so is one that only reads.

GVA has rules of its own, for example for guessed passwords or a firewall that was opened to everybody. What they say is listed
apart, as GVA's word: nothing here checked it, and it counts no problem. When such an alert is about the person who made a
change, the problem says so. For this GVA reads the logs a second time.

**What is kept:** how many connections, from how many addresses, on which port, the first and the last time, and the name of
whoever changed something or is named in an alert. No address of a visitor, no request and no line of a log is kept or written to a disk, and nothing
goes to an AI provider: GVA's AI is not used here, and it is started without any key but the ones for AWS. What logs said counts
for 30 days.

## Leave a problem as it is

Some problems are wanted, or wait for next week. Say so, with a reason, and they are listed apart and no longer counted:

```bash
stackweight security . --cloud reports --accept aws_sqs_queue.orders --reason "Made by hand next week" --until 2027-01-31
```

That writes `security-accepted.yaml` next to the code, to be committed and reviewed like the rest. `--accept` takes a resource, or
the name of one problem where a resource has several; the command then lists the names. `--accepted FILE` uses another file. To
take one back, delete its lines.

In the web app, a maintainer finds **Leave it as it is** under each problem, and **Show it again** in the list of those that were
left.

`--push` makes them one list. It sends the file along, and a problem on either list is no longer counted in both places, also with
`--fail-on`. What is in the file is taken back in the file. A key that may push can so leave a problem as it is; who has one is
up to you.

It holds for the problem as it was. When another port opens, another resource is part of it or it presses more than before, it is a
problem again, and so it is after the day given with `--until`.

## Hold a deployment to it

`--fail-on soon` ends with exit code 1 when there is something to fix now or soon. `--fail-on now` waits for the worst, and
`--fail-on look` takes everything but what is fine. What you left as it is does not count.

```bash
stackweight security . --run --fail-on soon
```

`--save cloud.json` keeps what the map needs of the running cloud, without secrets. Give that file to `--cloud` later to get the
same map again.

## Send it to the server

`--push` also sends what the map needs to the project on your server, in place of what was sent before. The security map has to be
on for the project; it is off until a maintainer switches it on.

```bash
stackweight security . --run --push
```

The server can also have the account read by itself, in the background and on a schedule, without anybody's terminal:
[Read your running cloud from the server](../deploy/security-scan.md).

### One map for each environment

Production and staging often run in accounts of their own. Say which one you read, and the server keeps a reading for each:

```bash
stackweight security . --run --push --env prod
stackweight security . --run --push --env staging
```

`--env` also reads the code for that environment, as it does everywhere else. A scan of the code that was read for `prod` then
gets the map of `prod`. Usual names for the same thing count as one, such as `prod` and `production`.

Without `--env`, the reading is the general one. It stands in for every environment that has none of its own, and the
**Security** tab says so.

Either way, the web app then shows the map on the project's **Security** tab, and the diagram has a
[Security lens](web.md#what-really-runs).

## What it does not do yet

- Some answers stay open because the file does not say what decides them: on Azure the rules of a network manager, and a
  Service Bus or Event Hubs list without an address in it, which may name networks; on Google Cloud who is in an instance group
  that was filled by hand, and rules for secure tags, whole countries or an address group. The map says "not known" and why.
- A [sign-in on the project's page](../deploy/security-scan.md#sign-in-to-your-clouds) has not been tried with a real account of ours
  either, only with the clouds' own libraries. It takes one role, app or service account for each cloud and environment: no chain of
  roles, no key that expires by itself, and one Azure subscription or Google Cloud project. There is no button that only tries it:
  each scan begins with that, and says what the cloud answered.
- A web firewall counts on AWS only, by what it does with a request that no rule names. Its rules are not read. What is behind
  Cloud Armor or a web application firewall on Azure is shown as open.
- A function URL that anyone may use is shown as open also when the policy lacks the second permission that AWS asks for on newer
  ones.
- A Cloud SQL server with a public address also answers its own proxy on port 3307, whatever its list says. That port is not shown.
- A finding that two scanners report in different words counts once only for topics that are easy to tell, such as logging,
  versioning, MFA or encryption, and when each scanner has one finding about it. In doubt it counts twice.
- How deep and how often the server reads, which regions, and which problems stay as they are is set for the whole project, not for
  each environment. The Security tab shows the environment of the newest scan of the code; the map of another one is in the
  diagram of a scan that was read for it.
- What an open door costs and carries is shown on the server only, where the estimate is, and it is what the estimate says, not
  what was measured.
- GVA's alerts are not matched with a resource, only with the person who made a change.
- On a way from one resource to the next, what a security group lets out is not looked at, and neither is whether two networks are
  joined: a way between two networks stays "not settled". On Azure and Google Cloud only the way in is checked.
- From logs, only those three kinds on AWS count, and only as files: flow logs that are kept in CloudWatch alone can't be read. A
  change that AWS made by itself, a rule for another firewall, and changes made from before the logs start have no name.
- A flow log without the flags or the direction of a connection can't tell a question from an answer. A connection from a low port
  to a port from 32768 up is then taken as an answer and not counted.
- It sends nothing to your machines to try a port. It says what the settings let through.

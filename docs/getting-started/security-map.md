# Look at the running cloud

Everything else in Stackweight works from your code alone. This step is optional and comes after a
deployment: it looks at what really runs, and lays it over the map from your code. You see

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

With a Terraform state, each problem also says where it comes from:

| Code and state | State and cloud | What it means |
| --- | --- | --- |
| The same | Different | Somebody changed it by hand, or another tool did |
| Different | The same | The code was changed and is not applied yet. That is no problem by itself |
| Different | Different | Both changed. When code and cloud are the same, the state is old, and the map says so |

Machines that a scaling group or a cluster starts by itself, and minor versions that the provider installs, are no
differences.

### Is it really open?

A firewall rule for every address does not make a machine reachable by itself. On AWS, Stackweight calls a resource open
only when the same port gets through everything in its way:

| What has to be open | It is closed when |
| --- | --- |
| Address | the resource has no public address |
| Route | its subnet has no route to an internet gateway |
| Network rules | the network ACL of its subnet stops the port, or the replies |
| Firewall | no security group lets the internet in. Two rules for half of all addresses each count as the internet, and so does a prefix list that adds up to that. A list that cloudg can't read, such as one that belongs to AWS, leaves the answer open |
| Listener | it is a load balancer that does not listen on the port |

One of them that is closed is enough, and the result names it. Services without a network of their own, such as S3, SQS and
Lambda, depend on one setting, which cloudg reads.

Other parts of the result:

- **Nobody knows whether the internet reaches it**: something in the way could not be read, for example because the role may
  not list route tables. This is never shown as closed.
- **Said by cloudg, but not so**: a finding or a path that these facts do not bear out, with the reason. It is not counted.
- **Not looked at**: what cloudg did not read, and what that leaves open.

## Hold a deployment to it

`--fail-on soon` ends with exit code 1 when there is something to fix now or soon. `--fail-on now` waits for the worst, and
`--fail-on look` takes everything but what is fine.

```bash
stackweight security . --run --fail-on soon
```

`--save cloud.json` keeps what the map needs of the running cloud, without secrets. Give that file to `--cloud` later to get the
same map again.

## What it does not do yet

- For Azure and Google Cloud, differences and findings are shown, and whether the internet reaches a resource is not worked out.
- cloudg does not read VPC Block Public Access. Where that is on, what is shown as open may be closed.
- Classic load balancers are looked at without their listeners, OpenSearch domains with a public address are shown as not known,
  and so is a machine that only IPv6 could reach.
- A finding that two scanners report in different words counts twice, unless cloudg knows that they are the same.
- Settings that the code tells Terraform to ignore (`ignore_changes`) are still compared, and there is no way yet to accept a
  difference for good.
- It sends nothing to your machines to try a port. It says what the settings let through.

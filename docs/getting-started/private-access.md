# See who gets in through Twingate, Tailscale or a tunnel

A database with no public address can still be open to a whole company, through a private access
service. Its connector runs inside the network and connects outwards, so no security group shows it.
Stackweight reads the resources of the Twingate and Tailscale providers and the tunnels of
Cloudflare, and shows who gets in through them, to what, and what the service costs.

## See who gets in

Take a server without a public address, and a group that may use SSH on it:

```hcl
resource "twingate_remote_network" "aws" { name = "aws" }
resource "twingate_group" "developers" { name = "Developers" }

resource "twingate_resource" "app" {
  name              = "app"
  address           = aws_instance.app.private_ip
  remote_network_id = twingate_remote_network.aws.id
  protocols = {
    tcp = { policy = "RESTRICTED", ports = ["22"] }
    udp = { policy = "DENY_ALL" }
  }
  access_group { group_id = twingate_group.developers.id }
}
```

```bash
stackweight access .
```

```text
Who can reach what:
RESOURCE                REACHED BY  ALLOWED IN
aws_instance.app        nobody      -
aws_instance.connector  nobody      -

Ways in that are not open to the internet:
SAID BY                THROUGH   WHO GETS IN  TO
twingate_resource.app  Twingate  Developers   aws_instance.app on tcp 22
  runs on Twingate: aws_instance.connector

Findings: none
```

The same list is in the **Access** tab of a resource in the web app, and under `private` with
`--format json`.

| Service | Who gets in | Where to |
| --- | --- | --- |
| Twingate | The groups and service accounts in `access_group`, `access_service` and `twingate_resource_access` | The `address` of the resource and its `protocols` |
| Tailscale | The groups and people in the `acls` and `grants` of `tailscale_acl`, comments included | The rule's destination, and the routes of `tailscale_device_subnet_routes` |
| Cloudflare tunnel | The access application of the same host name, or anyone when there is none | The service behind each host name, and the networks of `cloudflare_zero_trust_tunnel_cloudflared_route` |

An address is matched to the stack in three ways: a reference such as `aws_instance.app.private_ip`,
the same address or name written out, or a range that covers one of the stack's networks or subnets.
What the code leaves open, such as a policy kept in Tailscale's own console, is said and not guessed.

## What runs the connector

A machine or container that runs one of the programs is marked with its name, whether or not the
service's own resources are in the code:

| Where | What tells it |
| --- | --- |
| Containers (ECS, Kubernetes, Cloud Run, Container Apps) | The images `twingate/connector`, `tailscale/tailscale` and `cloudflare/cloudflared` |
| Helm | The charts of the Twingate connector and operator, the Tailscale operator and cloudflared |
| Start scripts | The lines that install or start the program |

The machine or container is priced like any other. The program itself adds nothing to the bill.

## What it costs

Twingate and Tailscale charge for the people of an account. So the account is one line of the
estimate, `twingate_account.plan` or `tailscale_tailnet.plan`, however many networks, connectors or keys
the code declares.

```bash
stackweight prices fetch twingate --out prices/twingate.jsonl.gz
stackweight prices fetch tailscale --out prices/tailscale.jsonl.gz
```

The code never names the plan. Stackweight takes the lowest one that has room for the people and for
what the code uses:

| Service | Free | Paid |
| --- | --- | --- |
| Twingate | Starter, up to 5 people | Teams up to 100 people. Business up to 500, or when the code has service accounts, access policies or many networks and resources |
| Tailscale | Personal, up to 6 people | Standard. Premium when the code sends logs to another service or has more than 10 groups |

Twingate's prices are those of yearly billing, which its pricing page shows first. Paying by the
month costs more. The largest plans have no public price, so they stay without one.

How many people there are comes from `twingate_user`, the members of the groups, or the people named in
the tailnet's policy. When the code names nobody, a small team of five is assumed, with a range. Say it yourself with `access_users` in a
[usage file](estimate.md#usage-figures), and Tailscale's tagged devices with `tagged_devices`:

```yaml
twingate_account.plan: {access_users: 24}
tailscale_tailnet.plan: {access_users: 24, tagged_devices: 80}
```

## Keys stay out

Connector tokens, auth keys and tunnel secrets are secrets. They are hidden before a scan is stored,
in settings and in start scripts, and are never asked for: no cost or limit depends on them.

# The security map

How often the [security map](../getting-started/security-map.md) is right about its two hardest questions: does the internet
reach this resource, and does one resource reach the next, and on which port? Measured on 29 December 2026.

Each case is an account with one question, and the answer follows from a documented rule of the cloud. The answer was
written down before the program saw the case. "Not known" is the right answer where cloudg could not read what decides.

| Cases | Seen while the rules were written? | Before | Now |
| --- | --- | ---: | ---: |
| 12 on AWS, from the research | yes, the rules were made with them | 6 | 12 |
| 30 on AWS | no | 26 | 30 |
| 20 on Azure | no | 14 | 20 |
| 20 on Google Cloud | no | 15 | 20 |
| 20 on AWS, from one resource to the next | no | 18 | 20 |
| 36 on all three, for what a newer cloudg writes down | no | 29 | 36 |
| 12 more, after the fixes for those 36 | no | 10 | 12 |
| 25 ways of several steps on AWS | yes, written together with the rules | | 25 |

**Read the "Before" column.** For the 138 cases that nobody had seen, it is the first and only run on them before any
correction: 112 of 138, or 81%. Every miss was then corrected, with a test, so "now" says that these cases stay
right, and not how the next unknown account will do. For the first 12, "before" is an unfinished version from the
day before.

## How it was done

- **Who wrote the cases** had cloudg's source code and the documentation of the clouds, and no look at the code, the tests
  or the documentation of this map.
- **On AWS** a case changes one small shop, whose list cloudg 1.0.2 wrote from a simulated account.
- **On Azure and Google Cloud** the raw answers of the clouds were made up, and cloudg 1.0.2 itself turned them into its list.
- **The 48 later cases** are about policies with conditions, Block Public Access, the own firewalls of databases and queues,
  firewall policies and groups. They need a cloudg newer than 1.0.2. The last 12 were written after the fixes for the first 36.
- **Right** means the same answer and, for what is open, exactly the same ports.
- **The internet** means at least half of all addresses. A port is open when anybody can connect, also when a password is
  asked for afterwards.

This is one case as the test reads it, shortened:

```json
{
  "case": "05-halves-beat-default-route",
  "resource": "tools-box",
  "internet": "yes",
  "ports": "443/tcp",
  "why": "The most specific route wins, so 0.0.0.0/1 and 128.0.0.0/1 to the internet gateway together cover every address before the 0.0.0.0/0 route to the NAT gateway applies.",
  "assets": ["what changes in the shop"]
}
```

Run them all, in a few seconds:

```bash
uv run pytest packages/core/tests/security/test_reach_cases.py packages/core/tests/security/test_inside_cases.py
```

## What no case shows

- **No real account.** Nothing here ran against a real AWS, Azure or Google Cloud account.
- **What a role may do.** The map passes on what cloudg says about rights, and nobody measured here how often that is right.
- **Ways of several steps that nobody had seen.** The 25 on AWS were written together with the rules.
- **From one resource to the next on Azure and Google Cloud.** The map does not work that out yet.
- **Facts that cloudg leaves out.** [The guide](../getting-started/security-map.md#what-it-does-not-do-yet) lists what stays "not
  known", and why.

## The 48 later cases

| Case | What decides | Right answer | First time | Now |
| --- | --- | --- | --- | --- |
| 01 | RestrictPublicBuckets on the account applies to every bucket and limits a bucket with a public policy to AWS services and the owner's own account, whatever the other three settings say | closed | right | right |
| 02 | BlockPublicPolicy only refuses new public policies; a public policy that is already on the bucket keeps working while RestrictPublicBuckets is off | open | right | right |
| 03 | There is no bucket policy, but the access list grants READ to the AllUsers group and IgnorePublicAcls is off on the bucket and the account, so anybody can list the bucket | open | right | right |
| 04 | The access list is private and nothing blocks public policies, but the bucket policy could not be read, so it may or may not let everybody in | not known | right | right |
| 05 | An explicit deny with NotPrincipal hits everybody except the named role, and a deny always wins over the public allow | closed | **open** | right |
| 06 | The allow is for everybody, but an explicit deny refuses every source address outside the office range 198.51.100.0/24, and a deny always wins | closed | right | right |
| 07 | This is the policy AWS puts on a new topic: the principal is everybody, but the AWS:SourceOwner condition only fits requests from the owner's own account | closed | right | right |
| 08 | The allow holds for every IPv4 address (aws:SourceIp 0.0.0.0/0), and the deny only refuses requests without TLS, which anybody can avoid by using HTTPS | open | right | right |
| 09 | Auth type NONE only switches off the signature check; the caller still needs a resource policy that allows lambda:InvokeFunctionUrl, and this function has none | closed | right | right |
| 10 | Auth type NONE together with the policy AWS writes for it (InvokeFunctionUrl for auth type NONE and InvokeFunction through the URL, for everybody) lets anybody call the URL | open | right | right |
| 11 | The principal is everybody, but aws:PrincipalOrgID only fits signed requests from accounts of the organisation | closed | right | right |
| 12 | The endpoint is public, but the access policy only lets two small address ranges in and anonymous requests from anywhere else are refused | closed | right | right |
| 13 | The endpoint is regional, but the resource policy denies every request that does not come through the one named VPC endpoint, and a deny always wins | closed | **not known** | right |
| 14 | The deny only refuses one small address range, so the rest of the internet keeps the allow of the resource policy | open, 443 | right | right |
| 15 | VPC Block Public Access is on in both directions and the exclusion of the VPC is allow-egress, which only lets connections out; connections from the internet stay blocked whatever the security group says | closed | right | right |
| 16 | VPC Block Public Access is on, but the subnet itself has an allow-bidirectional exclusion, so its route to the internet gateway works in both directions although the VPC has no exclusion | open, 443 | right | right |
| 17 | Routes, address and rules are all open, but VPC Block Public Access of the region could not be read, and it would stop everything from the internet gateway | not known | right | right |
| 18 | A port of a Classic Load Balancer is open only where a listener and its security group agree: 80 has a listener but no rule, and 8080 is the port of the machines behind it, with a rule but no listener | open, 443 | right | right |
| 19 | The machine has no public IPv4 address, but an IPv6 address is public by itself: ::/0 goes to an internet gateway and the group opens 22 to ::/0, while 443 is only open to IPv4 addresses | open, 22 | right | right |
| 20 | The IPv6 default route goes to an egress-only internet gateway, which lets connections out but none in, and the machine has no public IPv4 address | closed | right | right |
| 21 | The only wide rule names the AWS-managed list of CloudFront's own addresses, which are not the public internet, so a direct connection from anywhere else is dropped | closed | right | right |
| 22 | The web ACL lets through whatever no rule blocks (default action allow), so it filters bad requests but does not close the load balancer | open, 443 | right | right |
| 23 | The web ACL blocks whatever no rule allows (default action block), and the file holds only the names of the rules, so it does not say who is let in | not known | **open, 443** | right |
| 24 | The public endpoint is open to 0.0.0.0/1 and 128.0.0.0/1, which together are every IPv4 address; the cluster's security group does not guard the public endpoint | open, 443 | right | right |
| 25 | Without any address rule nobody on the internet gets in; the 0.0.0.0-0.0.0.0 rule stands for connections from inside Azure, not for every address | closed | right | right |
| 26 | Any matching rule lets an address in, and the two ranges together hold every IPv4 address | open, 3306 | right | right |
| 27 | Azure Cache for Redis starts to filter addresses only once it has a firewall rule, so with none and public access enabled everybody gets in, here also on the non-TLS port that is switched on | open, 6379, 6380 | right | right |
| 28 | With the default action Allow the service does not enforce its address rules, so the one office range that is listed shuts nobody out | open, 443, 5671-5672, 9093 | right | right |
| 29 | The default action is Deny, but Service Bus enforces it only when there is at least one address or virtual network rule; there is no address rule, and the file does not say whether there are virtual network rules | not known | **closed** | right |
| 30 | The network uses the default order, so VPC firewall rules come first and the one that matches 443 decides; the deny of the network firewall policy only sees what no VPC rule matched | open, 443 | right | right |
| 31 | The network evaluates its firewall policy before the VPC rules, and the policy denies 443 from anywhere, so the VPC rule that allows 443 is never asked | closed | right | right |
| 32 | Rules of the organisation come first: its allow for 22 is final although a VPC rule denies 22, its deny names another network as target, and everything else goes on to the VPC rules, where 443 is allowed | open, 22, 443 | **open, 443** | right |
| 33 | The first deny only covers addresses on threat lists, the allow for 8443 names the machine's own service account, and the allow for 3389 names another one, so 3389 ends at the implied deny | open, 8443 | **not known** | right |
| 34 | The only rule that opens 443 takes its sources from an address group, and the file says that there is a group but not which addresses are in it | not known | right | right |
| 35 | The address endpoint is closed to the outside, but the DNS endpoint of the control plane allows external traffic, and that one is reached through Google's public front end from anywhere (a login is still needed) | open, 443 | right | right |
| 36 | The machine has no public address, but the group that made it is behind an external passthrough load balancer, which hands packets over with the client's address: 443 is forwarded and allowed, 80 is forwarded but no rule allows it | open, 443 | **closed** | right |
| 37 | The allow is for everybody and for every action but writing and deleting, so it includes s3:GetObject; the deny takes away listing and the reading of the policy and the access lists, but not s3:GetObject, and nothing blocks public policies | open | right | right |
| 38 | Both allows are for everybody, but each asks for aws:SourceArn or aws:SourceAccount; only an AWS service that calls on behalf of the named topic or account sends these keys, and a condition on a key that a direct request doesn't have never fits | closed | right | right |
| 39 | The URL now has auth type AWS_IAM, so requests without a signature are refused; the policy still is the one from the time it was open, and its InvokeFunctionUrl allow only holds for auth type NONE, so it helps nobody any more, and InvokeFunction alone is not enough for the URL | closed | **not known** | right |
| 40 | The public endpoint only takes connections from the office range in publicAccessCidrs; the cluster's security group is open on 443, but it guards the private endpoint, which has private addresses only | closed | right | right |
| 41 | 443 is open to a prefix list that could not be read: the file has only its id, not its owner, its name or its ranges, so the list may be a few addresses or everybody; address, route and network access list are all open | not known | right | right |
| 42 | Disabling the execute-api endpoint only closes the default address; the regional custom domain api.shop.example still is mapped to the API, needs no client certificate, and the resource policy lets everybody call | open, 443 | **not known** | right |
| 43 | The machine has no public address, so nobody connects to it directly and its open port 80 is of no use; the balancer sends everything to port 8080, which the machine's group only opens to the group of an older balancer, not to that of the one in front, so nothing arrives through the balancer either | closed | right | right |
| 44 | Any matching server firewall rule lets an address in, and the rule left from a migration spans 2.0.0.0 to 213.255.255.255, over four fifths of all IPv4 addresses, although it is not 0.0.0.0 to 255.255.255.255 | open, 1433 | right | right |
| 45 | The default action is Deny and there is an address rule, so the rules are enforced and only the office range gets in; that public network access is enabled just means that the rules decide | closed | right | right |
| 46 | The firewall policy comes before the VPC rules and denies everything to machines with one secure tag; the VPC rule opens 443. Whether this machine has the tag is written nowhere in the file (network tags are something else), so either rule may decide | not known | right | right |
| 47 | A hierarchical policy only holds for what is below the folder it is attached to. The deny of everything is on the folder finance, which is not above this machine; the policy on retail is, and it only denies 22 and 3389, so 443 goes on to the VPC rule that allows it | open, 443 | right | right |
| 48 | The address endpoint is public, but its authorized networks only hold the office range, and the DNS endpoint refuses external traffic; the VPC rule for 443 does not apply to the control plane | closed | right | right |

## The 30 cases on AWS

| Case | What decides | Right answer | First time | Now |
| --- | --- | --- | --- | --- |
| 01 | The rules of all security groups on an interface are added together, so the second group opens 443 to everyone; 22 is open to 52.0.0.0/8 only and the ICMP rule (type 8) has no port | open, 443 | right | right |
| 02 | A subnet with no explicit route table association uses the VPC's main table, and here that one sends 0.0.0.0/0 to the internet gateway | open, 22 | right | right |
| 03 | Network ACL rules apply from the lowest number and stop at the first match: 90 denies 20-25 before 100 allows all, and the deny for 443 at 110 is never reached | open, 443 | right | right |
| 04 | Traffic must pass both the security group (8000-8100) and the network ACL (8050-9000), so only the overlap is open; replies leave through the outbound rule for 1024-65535 | open, 8050-8100 | right | right |
| 05 | The most specific route wins, so 0.0.0.0/1 and 128.0.0.0/1 to the internet gateway together cover every address before the 0.0.0.0/0 route to the NAT gateway is used | open, 443 | **closed** | right |
| 06 | The list of internet gateways could not be read, but the route 0.0.0.0/0 to igw-... has state active, which AWS shows only while that gateway exists and is attached to the VPC (otherwise: blackhole) | open, 443 | right | right |
| 07 | PubliclyAccessible gives the database a public address, all its subnets route to the internet gateway and its security group opens 5432 to everyone | open, 5432 | right | right |
| 08 | A Network Load Balancer created without security groups is not filtered by any, so an internet-facing one in public subnets accepts everyone on its listener ports (TLS runs over TCP) | open, udp 53, 853 | right | right |
| 09 | A load balancer answers only on ports that have a listener and that its security group lets in: 80 has a listener but no rule, 9000-9999 has a rule but no listener, 443 has both | open, 443 | right | right |
| 10 | A rule that names a prefix list applies to every CIDR in the list, and 0.0.0.0/1 plus 128.0.0.0/1 is all of IPv4 | open, 8443 | **closed** | right |
| 11 | The load balancer in front is internal, but the machine has a public address of its own in a public subnet and a rule for all protocols (-1) from 0.0.0.0/0, so it is reachable without the load balancer | open, every port | right | right |
| 12 | An explicit route table association replaces the main table, and this subnet's own table sends 0.0.0.0/0 to a NAT gateway, which accepts no connections from the internet | closed | right | right |
| 13 | The subnet's only default route has state blackhole (its NAT gateway was deleted), so traffic on it is dropped, and no route leads to the internet gateway that the VPC does have | closed | right | right |
| 14 | The default route's GatewayId is a virtual private gateway (vgw-...), which leads to a VPN and not to the internet; a subnet without a route to an internet gateway is not public | closed | right | right |
| 15 | ::/0 matches IPv6 sources only, so the public IPv4 address stays closed, and the VPC has no IPv6: its route tables hold neither an IPv6 local route nor ::/0 | closed | right | right |
| 16 | An egress-only internet gateway blocks connections that start on the internet, and over IPv4 the machine has no public address and only a NAT route | closed | right | right |
| 17 | A rule that names another security group admits only the private addresses of interfaces in that group; it does not take over that group's own rules, so the open 443 of shop-alb opens nothing here | closed | right | right |
| 18 | An internal load balancer has private addresses only, so the open security group and the public subnets (and its name) do not let the internet in | closed | right | right |
| 19 | With PubliclyAccessible false the database's name resolves to a private address and it has no public one, whatever its security group and subnets allow | closed | right | right |
| 20 | PubliclyAccessible alone is not enough: every subnet of the database's subnet group has only a NAT route, so there is no path through an internet gateway | closed | right | right |
| 21 | Network ACLs keep no state, so replies need an outbound rule: here only UDP may leave for the internet, the TCP answers from 443 are dropped and no connection is ever set up | closed | right | right |
| 22 | Security groups belong to a network interface: the one with the public address admits only 10.0.0.0/8, and the one with the open group has no public address | closed | right | right |
| 23 | The security groups could not be read, but it does not matter: the machine and its interface have no public address (and the VPC no IPv6), so nothing on the internet can address it | closed | right | right |
| 24 | Public address and route are there, but the machine's security group is not in the file (0 groups read, although the coverage says SUCCESS), so whether any port is let in cannot be told | not known | right | right |
| 25 | The public flag and public subnets are known, but the security groups were lost to throttling, and only they say whether 5432 is open to the internet | not known | right | right |
| 26 | Everything else is open, but every subnet has a network ACL that can deny the traffic, and the ACLs could not be read | not known | right | right |
| 27 | An internet-facing load balancer still needs subnets that route to an internet gateway, and the route tables could not be read | not known | right | right |
| 28 | The only rule admits the CIDRs of a prefix list whose entries are not in the file (cloudg reads only lists that the account owns), so it may hold a few addresses or all of them | not known | **closed** | right |
| 29 | The group that was read is closed, but rules of all groups add up and the second group on the interface (for example one shared by another account) is not in the file | not known | right | right |
| 30 | The load balancer's group admits 443 from a prefix list only, and the prefix lists could not be read | not known | **closed** | right |

## The 20 cases on Azure

| Case | What decides | Right answer | First time | Now |
| --- | --- | --- | --- | --- |
| 01 | Inbound traffic must pass the subnet NSG and then the NIC NSG: 22 is denied on the NIC at priority 100 before the allow at 200, 8080 never passes the subnet NSG, so only 443 is allowed by both | open, 443 | right | right |
| 02 | One rule whose source prefixes 0.0.0.0/1 and 128.0.0.0/1 add up to every IPv4 address opens 8000-8100/tcp and the Internet tag opens 53/udp; SSH is allowed from a quarter of the address space only | open, 8000-8100, udp 53 | right | right |
| 03 | A Basic SKU public IP is open by default and no network security group exists on the NIC or on the subnet, so nothing filters any port | open, every port | right | right |
| 04 | A Standard SKU public IP is closed to inbound traffic until a network security group allows it, and neither the NIC nor the subnet has one | closed | right | right |
| 05 | Only the NIC nic-gate-out has a public IP and its own NSG allows 8443; the NSG that allows 22 from anywhere is on the other NIC, which has no public address | open, 8443 | right | right |
| 06 | The public load balancer's inbound NAT rule sends 50001 to port 22 of this VM with the visitor's address kept, and the NSG, which sees the backend port, allows 22; 3389 is allowed too but no frontend leads to it | open, 22 | **closed** | right |
| 07 | The load balancer turns port 80 into 8080 before the NSG looks at the packet, and the NSG allows only 80, so DenyAllInBound drops what arrives on 8080; the VM has no public IP of its own | closed | right | right |
| 08 | The Internet tag is denied at priority 200, before the allow for any source at 300, and the earlier allows are for the VirtualNetwork and AzureLoadBalancer tags, which hold no internet address here | closed | right | right |
| 09 | The subnet's route table sends 0.0.0.0/0 to next hop None, so every answer to an internet address is dropped and no connection can be made through the public IP although the NSG allows 22 | closed | right | right |
| 10 | One allow is for members of asg-web, but this NIC is in asg-db; the other names the public IP as destination, and an NSG sees the private address after Azure has translated the public one, so neither matches and DenyAllInBound decides | closed | **not known** | right |
| 11 | The gateway listens on its public frontend on 80 and 443, but the NSG on its subnet allows clients in on 443 only; 65200-65535 is open to the GatewayManager tag, not to the internet | open, 443 | **two ports too many** | right |
| 12 | Public network access is on and a server firewall rule covers 0.0.0.0 to 255.255.255.255, so any address may connect to 1433 | open, 1433 | right | right |
| 13 | The firewall has one office address and the 0.0.0.0-0.0.0.0 rule, which means Azure services only; every other address is refused | closed | right | right |
| 14 | Public network access is on, so the server's IP firewall rules decide, and cloudg does not read those rules on its Resource Graph path (the file holds none, not even an empty list) | not known | right | right |
| 15 | A flexible server in public access mode is open only to the addresses in its firewall rules, and cloudg never lists those rules | not known | right | right |
| 16 | Ingress is marked external, but the app runs in an internal environment, which has no public endpoint: external there means the whole virtual network | closed | **open** | right |
| 17 | The VM has a Standard public IP and its NIC names an NSG and a subnet, but both live in a resource group that the reader could not see, so the rules that decide are not in the file | not known | right | right |
| 18 | There is no NSG on the NIC or the subnet, so the SKU of the public IP decides (Basic is open by default, Standard is closed), and the public IP is in a resource group that the reader could not see | not known | right | right |
| 19 | The VM has no public IP and its NSG allows 8080 from the internet; the NIC is in the pool of a load balancer that the reader could not see, so whether its frontend is public, and which rules it has, is not in the file | not known | **closed** | right |
| 20 | A network manager with SecurityAdmin over this subscription exists, its deny rules would be evaluated before the NSG that allows 443, and both listings of its configurations and groups failed | not known | **open** | right |

## The 20 cases on Google Cloud

| Case | What decides | Right answer | First time | Now |
| --- | --- | --- | --- | --- |
| 21 | The deny of 22 at priority 900 comes before the allow of 22 and 443 at 1000, and the deny of everything at 100 is disabled and so not enforced | open, 443 | right | right |
| 22 | The rule for 8443 targets the service account this instance runs as; the rule for 22 targets the tag 'bastion', which the instance does not carry | open, 8443 | right | right |
| 23 | Two rules, one for 0.0.0.0/1 and one for 128.0.0.0/1, together let every IPv4 address in on 8000-8100/tcp and 53/udp | open, 8000-8100, udp 53 | right | right |
| 24 | The instance has no external address, but an external passthrough forwarding rule on 8080 delivers packets to its target pool with the visitor's address kept, and the firewall allows 8080 from anywhere; 22 is allowed too but not forwarded | open, 8080 | **closed** | right |
| 25 | The PostgreSQL instance has a public address and its authorized networks hold 0.0.0.0/0, so any address may connect to 5432; TLS being required does not close it | open, 5432 | right | right |
| 26 | Public IP is switched off (ipv4Enabled false) and the only address is private; the 0.0.0.0/0 entry left in the authorized networks applies to a public address that does not exist | closed | right | right |
| 27 | Only the nodes are private: the control plane keeps its external endpoint and authorized networks are not enabled, so any address can open 443 on it | open, 443 | right | right |
| 28 | The IP endpoints are off, but the control plane also has a DNS-based endpoint, which can be opened to traffic from outside (allowExternalTraffic) without regard to authorized networks, and cloudg does not write that setting | not known | **closed** | right |
| 29 | A forwarding rule with scheme EXTERNAL_MANAGED puts a regional external Application Load Balancer on an external address, and it accepts connections from any address on its port 443; no VPC firewall rule applies to that hop | open, 443 | right | right |
| 30 | The allow and the deny for 22 have the same priority, 1000, and at equal priority the deny wins | closed | right | right |
| 31 | The only ingress allows are for the source tag 'app', which stands for internal addresses of tagged instances, and for 10.0.0.0/8; the 0.0.0.0/0 rule is an egress rule, so the implied deny of ingress decides | closed | right | right |
| 32 | The allow for 25 and 443 is for ::/0, which matches IPv6 sources only; the instance has only an IPv4 address and no rule lets an outside IPv4 address in | closed | right | right |
| 33 | A firewall rule works only in its own network: the open rule for 22 and 443 belongs to 'default', and the instance is in 'stage', whose only rule is for 10.0.0.0/8 | closed | right | right |
| 34 | The network's only route to the internet gateway applies to instances tagged 'nat-gw', which this one is not, so it has no path back to an internet address although the firewall allows 443 | closed | right | right |
| 35 | Ingress is 'internal', so Cloud Run refuses requests that come from the internet, whatever its URL; there is no load balancer in the project | closed | right | right |
| 36 | The instance is in two networks, only 'edge' lets the internet in on 443, and cloudg writes the external address without saying which interface has it | not known | **open** | right |
| 37 | The asset listing broke off after the instance, its network and its routes were read and before any firewall rule was, so the rules that decide are not in the file | not known | right | right |
| 38 | ListAssets was denied and cloudg fell back to the search API, whose summaries hold no addresses, networks or firewall rules | not known | **closed** | right |
| 39 | A VPC rule allows 443 from anywhere and a network firewall policy denies it; which comes first is set by networkFirewallPolicyEnforcementOrder on the network, and cloudg does not write that setting | not known | right | right |
| 40 | The instance has no external address and the firewall allows 1935 from anywhere; an external passthrough load balancer sends 1935 to the group stream-group, and cloudg writes the group without its members, so whether this instance is one of them is not in the file | not known | **closed** | right |

---

*Work on these answers goes on. New clouds, services and kinds of question get cases of their own, written before the program
sees them.*

## The 20 cases from one resource to the next on AWS

Who wrote these had a description of the facts and the rules of AWS, and no look at the map either.

| Case | What decides | Right answer | First time | Now |
| --- | --- | --- | --- | --- |
| 1 | A rule whose source is its own group admits every member of that group | open, 7946, 7946 (UDP) | right | right |
| 2 | Rules of all groups on a resource add up and a group can only allow, so the unreadable one cannot take these ports away | open, 8080, 9090 | right | right |
| 3 | Stateless ACLs pass the request on 5432 and the reply to 1024-65535 in both subnets | open, 5432 | right | right |
| 4 | Network ACLs filter only traffic that crosses a subnet border, not traffic inside one subnet | open, 6379 | right | right |
| 5 | A port works only if the group and every ACL on the way allow it, and the earlier deny wins for 8060-8065 | open, 8050-8059, 8066-8080 | right | right |
| 6 | The two /25 rules together hold every address of the /24 on 443 only, and the ACL allow stands before the wider deny | open, 443 | **not known** | right |
| 7 | The ACL has no entry for TCP 53, so its default deny leaves only UDP 53, with replies on UDP 1024-65535 | open, 53 (UDP) | **closed** | right |
| 8 | From subnet-a the deny does not match, and from subnet-b the traffic stays in the subnet where the ACL is not applied | open, 5432 | right | right |
| 9 | A self-referencing rule admits only members of that group, and the only address rule holds another subnet | closed | right | right |
| 10 | The first matching ACL entry denies the whole source subnet, so no security group rule could help | closed | right | right |
| 11 | ACLs are stateless and the target's outbound entries do not hold the client's ephemeral ports | closed | right | right |
| 12 | ACLs are stateless and the reply to an ephemeral port matches no inbound entry of the source's subnet | closed | right | right |
| 13 | Group and ACL share only ICMP, which carries no TCP or UDP connection, and the ACL drops TCP 9100 | closed | right | right |
| 14 | The group allows only UDP and the target's ACL allows only TCP in, so no protocol passes both | closed | right | right |
| 15 | A group without ingress rules admits nothing, whether or not the VPCs are peered | closed | right | right |
| 16 | Only addresses in the lower /25 are admitted and the source's address in the /24 is not known | not known | right | right |
| 17 | Private traffic between VPCs needs peering or a transit gateway with routes, which the data does not show | not known | right | right |
| 18 | The reply must pass the target subnet's stateless outbound ACL, which could not be read | not known | right | right |
| 19 | The addresses in the prefix list are not in the data, so it may or may not hold the source | not known | right | right |
| 20 | It works while the database sits in subnet-b and fails in subnet-c, whose ACL denies the source | not known | right | right |

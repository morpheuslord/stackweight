# Read your running cloud from the server

The [security map](../getting-started/security-map.md) shows what runs in your cloud over your code. You can make it from a
terminal. This page has the server do it instead: somebody asks for a scan, goes on working, and the map is there when it is
done.

!!! note "An early version"
    It is new in 1.1.0 and has not run on a real account of ours yet: check a problem before you act on it.
    [What it does not do yet](../getting-started/security-map.md#what-it-does-not-do-yet) says what is missing.

It is optional and off. It starts one more container, `security-scanner`, with
[cloudg](https://github.com/morpheuslord/cloudg) and three more scanners in it: Prowler, Checkov and Trivy. Nothing else in
Stackweight signs in to your cloud, and everything else works without this.

## Set it up

You need a project whose code has been pushed, and an administrator of the server for the first two steps, which are done once
for all projects.

1. **Make a scanner key.** Open **Instance administration**, **Scanner**, give the key a name and press **Create key**. Copy it: it
   is shown once.
2. **Start the scanner with it.** In `.env`, or in the Environment box of Komodo:

    ```sh
    SCANNER_KEYS=swk_...
    ```

    With Docker Compose, start the profile with `docker compose --profile security-scan up -d`. In Komodo, add
    `COMPOSE_PROFILES=security-scan` to the Environment box and deploy. When you use another profile already, put a comma between
    them. The first start downloads about 700 MB.

3. **Switch the map on for the project.** Open the project, press Ctrl+K and choose **Security map of the running cloud**, then
   **Switch it on**. It takes a maintainer of the project. From then on the project has a **Security** tab.
4. **Sign in to your cloud.** At the end of that tab, under **Sign-in to your clouds**, press **Set up** next to AWS, Azure or Google
   Cloud. There are [two ways](#sign-in-to-your-clouds).

Now press **Read the cloud now**.

## Sign in to your clouds

A maintainer of the project sets this on its **Security** tab, for each cloud. The scanner gets the sign-in only for a scan of this
project and only while the scan runs. It needs an access that may read and nothing more: it never changes anything, and with the
access below it could not.

### OpenID Connect, without a stored key

This is the better way: there is no key that somebody could take. Your cloud trusts your Stackweight server for this one project, and
the server signs a token of 20 minutes whenever a scan needs one.

1. Choose **OpenID Connect**. The page shows commands made for this project.
2. Run them once in the cloud's own shell: AWS CloudShell, Azure Cloud Shell with Bash, or Google Cloud Shell. The person who runs
   them has to be allowed to make roles there.
3. Enter what they print at the end, and save.

| Cloud | What the commands make | What it may do |
| --- | --- | --- |
| AWS | An identity provider for the server, once for each account, and a role | The managed policies `SecurityAudit` and `ViewOnlyAccess` |
| Azure | An app with a federated credential | The role Reader on the subscription |
| Google Cloud | A workload identity pool with the server as its provider, once for each Google Cloud project, and a service account | The roles Viewer and Security Reviewer |

The cloud checks a token with the public keys of your server, so it has to reach
`https://your-server/api/v1/cloud-identity/` from the internet, at an address with HTTPS and without a port. Only the server's
name and its public keys are there. When the server is behind a sign-in of its own, such as Cloudflare Access, let everybody reach
this one path: [in Cloudflare](komodo.md#let-the-clouds-check-a-sign-in) it is an application with a bypass. A server
that is only reachable at home or in a company network can't use this way. The page says so, and a stored key works there.

### A stored key

| Cloud | What to enter | Whose it is |
| --- | --- | --- |
| AWS | An access key ID that starts with `AKIA`, and its secret | A user with the managed policies `SecurityAudit` and `ViewOnlyAccess` |
| Azure | The tenant, client and subscription IDs, and the client secret | An app with the role Reader on the subscription |
| Google Cloud | The whole JSON key file | A service account with the roles Viewer and Security Reviewer |

For AWS, with its command line:

```sh
aws iam create-user --user-name stackweight-scanner
aws iam attach-user-policy --user-name stackweight-scanner --policy-arn arn:aws:iam::aws:policy/SecurityAudit
aws iam attach-user-policy --user-name stackweight-scanner --policy-arn arn:aws:iam::aws:policy/job-function/ViewOnlyAccess
aws iam create-access-key --user-name stackweight-scanner
```

The last command shows the key and its secret once.

The server keeps the key encrypted with `SECRET_KEY_ENCRYPTION`, and nobody can read it on the page again. To replace it, press
**Change** and enter the new one.

### Change or remove a sign-in

**Remove** forgets it on the server. What the cloud trusts or issued stays there until you delete it: the role, the app or the service
account, whose names start with `stackweight-`, or the key.

When the code is read for environments that run in accounts of their own, choose the environment under **Used for** and give each its
sign-in. An environment without one uses the one for **every other environment**. An environment with a sign-in is named with at most 80
letters, digits and dashes.

### In the scanner's own settings

The sign-in can also stay out of the server altogether and be given to the container, as [below](#a-sign-in-in-env). It counts where
the page has none, and only with a key of the project instead of the one for all projects.

## Scan

![The Security map of a project: how the reading went, then what to fix now, with the cause and the fix.](../assets/screenshots/security-map-light.png)

On the **Security** tab, press **Read the cloud now**. The answer comes at once, and the scanner takes the scan within ten seconds.
The page says what it does and for how long. You can leave the page; the scan goes on without it, and the result waits for you.

- **Cancel** stops the scanner within half a minute, and what it had read is thrown away.
- **A scan that fails** says why. You can start another right away.
- **The last map stays** until a new one is complete: a scan that fails or is cancelled does not take it away.

Everybody who may upload a scan of the code may read the cloud. A project has one scan at a time, or one for
[each environment](#one-scanner-for-each-environment). Two projects in the same AWS account
wait for each other, so that they do not use up the account's limit on questions together.

A deployment can end with a look at the cloud. A key that may push can also ask for a scan:

```sh
curl -X POST "$SERVER/api/v1/projects/$PROJECT/security/scans" -H "Authorization: Bearer $KEY"
```

The [HTTP API](../reference/api.md#scans) has the rest: how it goes, cancel, and the map as JSON.

## Settings

At the end of the **Security** tab, under **How the cloud is read**, all of them optional:

| Setting | In the API, under `cloud_security` | Meaning |
| --- | --- | --- |
| On for this project | `enabled`: `false`, `true` | Whether this project has a security map at all. Off by default |
| How deep | `depth`: `map`, `full` | **Map**, the default, has cloudg read the account, which takes minutes. **Full scan** also runs Prowler, Checkov and Trivy, which can take an hour and more, and most of the container's 4 GB of memory |
| By itself | `schedule`: `off`, `daily`, `weekly` | Start a scan by itself, when a scanner is connected. Never, by default |
| Regions | `regions`: a list | Read these regions instead of those the code uses. `all` reads every one |

In a full scan, Prowler asks the account, Trivy looks at the container images that run, and Checkov looks at Terraform that
cloudg writes from what runs. When one of them can't look, the map says so.

These are for the container, in `.env`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `SCANNER_KEYS` | | The key for all projects, or keys of single projects with commas between them |
| `SCANNER_MEM_LIMIT` | `4g` | The most memory it may use |

### A sign-in in .env

These give the scanner a sign-in of its own, instead of the one on the project's page. It then needs a key of the project: open the
project's **Access** page, **New key**, and tick only **Read the cloud**. The page's sign-in goes first for each cloud that has one.

| Setting | Default | Meaning |
| --- | --- | --- |
| `SCANNER_CLOUDS` | `aws` | The clouds that it is signed in to: `aws`, `azure`, `gcp`, with commas |
| `SCANNER_ENVIRONMENT` | | The environment that it is signed in to, such as `prod`, [see below](#one-scanner-for-each-environment). Empty for all of them |
| `SCANNER_AWS_ACCESS_KEY_ID`, `SCANNER_AWS_SECRET_ACCESS_KEY`, `SCANNER_AWS_SESSION_TOKEN` | | An AWS access key |
| `SCANNER_AWS_PROFILE` | | A profile of the file `aws-config` |
| `SCANNER_AZURE_TENANT_ID`, `SCANNER_AZURE_CLIENT_ID`, `SCANNER_AZURE_CLIENT_SECRET`, `SCANNER_AZURE_SUBSCRIPTION_ID` | | An Azure service principal with the role Reader |
| `SCANNER_GOOGLE_PROJECT` | | The Google Cloud project, with the key file `google.json` |
| `SCANNER_SIGN_IN_DIR` | `./sign-in`, in Komodo `./data/sign-in` | A folder with the files below |
| `SCANNER_LOGS` | | A bucket or folder with logs of AWS, [see below](#read-the-logs-too). Not read as long as it is empty |
| `SCANNER_LOGS_DAYS` | `7` | How many days back they are read, at most 30 |

Files work as well as variables. Put any of these into the folder: `keys` with the Stackweight keys, `aws-credentials` and
`aws-config` as the AWS command line writes them, and `google.json`, the key of a service account with the roles Viewer and Security
Reviewer. The container reads them as user 1000, so they have to be readable for it, and it can't change them.

### Read the logs too

The scanner can also read logs of AWS, so that the map says who changed something, when, and whether anybody on the internet used
what is open. It works with [a sign-in in .env](#a-sign-in-in-env) only, and is off until you name the bucket:

```sh
SCANNER_LOGS=s3://my-logs/AWSLogs
SCANNER_LOGS_DAYS=7
```

VPC flow logs, the logs of an Application Load Balancer and CloudTrail count; other files in the bucket are passed over.
`SecurityAudit` and `ViewOnlyAccess` do not let anybody read what is in a bucket, so give the scanner this as well:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::my-logs" },
    { "Effect": "Allow", "Action": "s3:GetObject", "Resource": "arn:aws:s3:::my-logs/AWSLogs/*" }
  ]
}
```

Only the scanner knows the bucket: the server can't name one. [GVA](https://github.com/morpheuslord/GPT_Vuln-analyzer), which reads the
files, runs in the same container, without its AI and without a key for one. No log is kept, not even for the time of the scan.
[What is kept](../getting-started/security-map.md#ask-the-logs-as-well) are counts and the names of those who changed something, and the
server deletes those 30 days after the last log. When the logs can't be read, the map is there all the same and says so.

### Several accounts

With sign-ins on the projects' pages, one container reads any number of accounts, one after the other. With a sign-in in `.env`, one
container has one per cloud: run one for each account, with the keys of its projects. The scanner also runs without a container, on any machine with cloudg and Stackweight:

```sh
STACKWEIGHT_SCANNER_KEYS=swk_... stackweight agent scanner --url https://stackweight.example.com
```

### One scanner for each environment

When production and staging run in accounts of their own, the easy way is a sign-in for each
[on the project's page](#change-or-remove-a-sign-in), and one scanner. With sign-ins in `.env`, start one scanner for each environment. Give
each a key of the project of its own, the sign-in to its account, and the name of its environment:

```sh
SCANNER_KEYS=swk_...
SCANNER_ENVIRONMENT=prod
```

A scanner with a name gets only the scans of that environment, and what it reads is kept for it. **Read the cloud now** asks for
the environment that the newest scan of the code was read for, in the regions of that code. The schedule asks every scanner that is
connected, each for its own environment.

A scanner without a name makes the general reading, which every environment without a reading of its own gets. A name that no
scanner has can't be read: the server says so and starts nothing. Two scanners can't share a key, because the server tells them
apart by it.

Over the API, add the name to the address: `.../security/scans?environment=prod`.

## What it can see, and what it can't

- The scanner has no password of the database, of Redis or of the server, no encryption key, and no port that is open. It is on a
  network of its own, with nothing on it but the server.
- It asks the server for work. The server never calls it, and can only name clouds and regions, not commands.
- A sign-in in `.env` stays with it, and the server never gets it. One from the project's page is kept on the server, and goes to
  the scanner that runs a scan of this project, for the time of the scan. It is in memory there and gone afterwards. Neither is in
  a log or in what is kept of the cloud.
- Whoever has a scanner key can start a scanner of their own and so get the sign-ins of the projects that the key is for. Keep it like
  the sign-ins themselves, and revoke it under **Scanner** or on the project's **Access** page when it may have leaked. The audit
  log of the organisation has every sign-in that is set, removed or used.
- cloudg's files are kept in memory while a scan runs, and are gone after it. What goes to the server is what the map needs:
  identifiers, addresses, firewall rules, the settings that are compared, and findings. No values of variables, no secrets, no
  content of buckets or databases.
- Between containers of the stack, the scanner talks plain HTTP to the server. To a server anywhere else it insists on HTTPS.

The container can write to two places only: its memory, which is empty again when a scan is over, and the volume `scanner-cache`,
where Trivy keeps its lists of known holes. You can delete that volume at any time.

A release of Stackweight stops when Trivy finds a critical hole with a fix in this image. One that can wait is listed with a
reason and a last day in `docker/scanner-holes.toml` of the repository.

## When something does not work

The page shows the reason of a failed scan. The log of the container says the same: `docker compose logs security-scanner`.

| What it says | What to do |
| --- | --- |
| No scanner is asking for work | The container is not running, its key is one of another project, or its key is the one for all projects and this project has no sign-in on its page yet |
| `AWS did not accept the sign-in of this project`, with the cloud's own reason | With OpenID Connect, most often the cloud can't reach `/api/v1/cloud-identity/`, or its trust names another project or environment. Run the commands of the page again |
| `Waiting for a newer scanner` | The container is older than the server. Give both the same version |
| `no key: set STACKWEIGHT_SCANNER_KEYS` | Fill in `SCANNER_KEYS`, or the file `keys`, and start it again |
| `cloudg could read nothing of the account` | The first reason is behind it, mostly a sign-in that is missing or has expired |
| `The code runs on Azure`, and there is a sign-in to AWS only | Add a sign-in to Azure on the page. With one in `.env`, name the cloud in `SCANNER_CLOUDS` too |
| The scanner stopped answering while it read the account, twice | Most often it ran out of memory. Raise `SCANNER_MEM_LIMIT`, or choose **Map** |
| Reading the account took longer than 4 hours | Read fewer regions, or no full scan |

A server or a scanner that starts again in the middle of a scan does no harm. The server keeps the scan, and the scanner begins it
once more, one time. After that it counts as failed, and you can start another.

## Switch it off

Turn off **On for this project**, and scans of the project stop. **Delete the reading** deletes what was read, of every environment. Leave
the profile out of `docker compose up`, and remove the container with
`docker compose --profile security-scan rm --stop security-scanner`.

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

You need a project whose code has been pushed, and a sign-in to its cloud that may only read. On AWS, make a user or a role
with the managed policies `SecurityAudit` and `ViewOnlyAccess`. The scanner never changes anything, and with these policies it
could not. With the AWS command line and a user:

```sh
aws iam create-user --user-name stackweight-scanner
aws iam attach-user-policy --user-name stackweight-scanner --policy-arn arn:aws:iam::aws:policy/SecurityAudit
aws iam attach-user-policy --user-name stackweight-scanner --policy-arn arn:aws:iam::aws:policy/job-function/ViewOnlyAccess
aws iam create-access-key --user-name stackweight-scanner
```

The last command shows the key and its secret once. Delete the key when you stop using the scanner.

1. **Make a key.** Open the project's **Access** page, **New key**, and tick only **Read the cloud**. The key can take scans of
   this project and send what they read, and nothing else.
2. **Give the scanner the key and the sign-in.** In `.env`, or in the Environment box of Komodo:

    ```sh
    SCANNER_KEYS=swk_...
    SCANNER_AWS_ACCESS_KEY_ID=...
    SCANNER_AWS_SECRET_ACCESS_KEY=...
    ```

3. **Start it.** With Docker Compose:

    ```sh
    docker compose --profile security-scan up -d
    ```

    In Komodo, add `COMPOSE_PROFILES=security-scan` to the Environment box and deploy. When you use another profile already, put
    a comma between them. The first start downloads about 700 MB.

4. **Switch the map on for the project.** Open the project, press Ctrl+K and choose **Security map of the running cloud**, then
   **Switch it on**. It takes a maintainer of the project. From then on the project has a **Security** tab.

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
| `SCANNER_KEYS` | | One key per project, with commas between them |
| `SCANNER_CLOUDS` | `aws` | The clouds that it is signed in to: `aws`, `azure`, `gcp`, with commas |
| `SCANNER_ENVIRONMENT` | | The environment that it is signed in to, such as `prod`, [see below](#one-scanner-for-each-environment). Empty for all of them |
| `SCANNER_AWS_ACCESS_KEY_ID`, `SCANNER_AWS_SECRET_ACCESS_KEY`, `SCANNER_AWS_SESSION_TOKEN` | | An AWS access key |
| `SCANNER_AWS_PROFILE` | | A profile of the file `aws-config` |
| `SCANNER_AZURE_TENANT_ID`, `SCANNER_AZURE_CLIENT_ID`, `SCANNER_AZURE_CLIENT_SECRET`, `SCANNER_AZURE_SUBSCRIPTION_ID` | | An Azure service principal with the role Reader |
| `SCANNER_GOOGLE_PROJECT` | | The Google Cloud project, with the key file `google.json` |
| `SCANNER_SIGN_IN_DIR` | `./sign-in`, in Komodo `./data/sign-in` | A folder with the files below |
| `SCANNER_LOGS` | | A bucket or folder with logs of AWS, [see below](#read-the-logs-too). Not read as long as it is empty |
| `SCANNER_LOGS_DAYS` | `7` | How many days back they are read, at most 30 |
| `SCANNER_MEM_LIMIT` | `4g` | The most memory it may use |

Files work as well as variables. Put any of these into the folder: `keys` with the Stackweight keys, `aws-credentials` and
`aws-config` as the AWS command line writes them, and `google.json`, the key of a service account with the roles Viewer and Security
Reviewer. The container reads them as user 1000, so they have to be readable for it, and it can't change them.

### Read the logs too

The scanner can also read logs of AWS, so that the map says who changed something, when, and whether anybody on the internet used
what is open. It is off until you name the bucket:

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

One container has one sign-in per cloud. For projects in different accounts, run one container for each, with the keys of its
projects. The scanner also runs without a container, on any machine with cloudg and Stackweight:

```sh
STACKWEIGHT_SCANNER_KEYS=swk_... stackweight agent scanner --url https://stackweight.example.com
```

### One scanner for each environment

When production and staging run in accounts of their own, start one scanner for each. Give each a key of its own, the sign-in to
its account, and the name of its environment:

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
- Its sign-in to your cloud stays with it. The server never gets it, and it is not in any log.
- cloudg's files are kept in memory while a scan runs, and are gone after it. What goes to the server is what the map needs:
  identifiers, addresses, firewall rules, the settings that are compared, and findings. No values of variables, no secrets, no
  content of buckets or databases.
- Between containers of the stack, the scanner talks plain HTTP to the server. To a server anywhere else it insists on HTTPS.

The container can write to two places only: its memory, which is empty again when a scan is over, and the volume `scanner-cache`,
where Trivy keeps its lists of known holes. You can delete that volume at any time.

A release of Stackweight stops when Trivy finds a critical hole with a fix in this image. One that can wait is listed with a
reason and a last day in
[`docker/scanner-holes.toml`](https://github.com/morpheuslord/stackweight/blob/main/docker/scanner-holes.toml).

## When something does not work

The page shows the reason of a failed scan. The log of the container says the same: `docker compose logs security-scanner`.

| What it says | What to do |
| --- | --- |
| No scanner is asking for work | The container is not running, or its key is not one of this project. Its log says which |
| `no key: set STACKWEIGHT_SCANNER_KEYS` | Fill in `SCANNER_KEYS`, or the file `keys`, and start it again |
| `cloudg could read nothing of the account` | The first reason is behind it, mostly a sign-in that is missing or has expired |
| `The code runs on Azure, and the scanner is signed in to AWS` | Add the cloud to `SCANNER_CLOUDS`, with a sign-in |
| The scanner stopped answering while it read the account, twice | Most often it ran out of memory. Raise `SCANNER_MEM_LIMIT`, or choose **Map** |
| Reading the account took longer than 4 hours | Read fewer regions, or no full scan |

A server or a scanner that starts again in the middle of a scan does no harm. The server keeps the scan, and the scanner begins it
once more, one time. After that it counts as failed, and you can start another.

## Switch it off

Turn off **On for this project**, and scans of the project stop. **Delete the reading** deletes what was read, of every environment. Leave
the profile out of `docker compose up`, and remove the container with
`docker compose --profile security-scan rm --stop security-scanner`.

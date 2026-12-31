# Comment on pull requests

A build can write what a change costs, and why, on the pull request it runs for, and stop the change when it is over
your limits or when a resource misses a tag. There is one comment. Every later build changes it instead of adding
another. After the merge the same build records the scan, so the next pull request is compared with it.

On GitHub it is an action, on GitLab a template. Both need 1.1.0, or its test release 1.1.0.dev2. It works from your build alone:
the build's own token writes the comment. Your Stackweight server needs no access to your repository, and never gets
any.

## Before you start

1. The repository is a Stackweight project with a scan of the main branch on your server.
   [Scan from your terminal](agent.md) takes five minutes.
2. `.stackweight/project` and `.stackweight/load` are in git.
3. In the web app, open the project's **History**, then **Agent**. Under **Agent keys**, choose **New key** and tick
   **Read results** as well as **Send scans**. The same page has the files below with your server's address in them.
4. The build can reach your server. A server at home that only your own network sees needs a runner in that
   network, or a public address.

Only want to check tags? Then you need none of this: see [Tags alone](#tags-alone).

## GitHub

Keep the key as a repository secret named `STACKWEIGHT_AGENT_KEY`, under **Settings > Secrets and variables >
Actions**. Then add this file, and change the address, the limits and the tags:

```yaml title=".github/workflows/stackweight.yml"
name: Stackweight

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read
  pull-requests: write

jobs:
  stackweight:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: morpheuslord/stackweight@v<version>
        with:
          server: https://sw.example.com
          key: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
          fail-if: |
            cost>+10%
            users<100000
          require-tags: |
            owner
            env=prod|staging
```

To keep a change from being merged over a limit, make `stackweight` a required check in the rules of your main branch.

| Input | What it takes |
| --- | --- |
| `server` | Address of your Stackweight server. Without one, only tags are checked |
| `key` | The agent key, from a secret |
| `fail-if` | [Limits](compare.md#in-a-script) on cost and users, one on each line. Leave it out to only comment |
| `require-tags` | [Tags](#tags-that-resources-must-have), one on each line |
| `folder` | The folder with `.stackweight` in it, when it isn't the top of the repository |
| `github-token` | What writes the comment. It is the build's own token unless you give another |

The action runs on Linux and Windows, brings its own Python and leaves the one of your build alone. The same text is on
the summary page of the build. A tag such as `v1.1.0` can be moved, so for a stricter build write the commit of the
release after the `@` instead.

## GitLab

GitLab's own job token can read comments but not write them, so make a token once:

1. In the project, open **Settings > Access tokens**. Make one with the role **Reporter** and the scope **api**.
2. Under **Settings > CI/CD > Variables**, add it as `STACKWEIGHT_COMMENT_TOKEN`, masked.
3. Add the key as `STACKWEIGHT_AGENT_KEY`, masked too.

Leave **Protect variable** off for both, or builds of merge requests don't get them.

```yaml title=".gitlab-ci.yml"
include:
  - remote: https://raw.githubusercontent.com/morpheuslord/stackweight/v<version>/ci/gitlab.yml

variables:
  STACKWEIGHT_AGENT_URL: https://sw.example.com
  STACKWEIGHT_FAIL_IF: "cost>+10%; users<100000"
  STACKWEIGHT_REQUIRE_TAGS: "owner; env=prod|staging"
```

It works on gitlab.com and on a GitLab of your own that can reach GitHub. If the project has a `.gitlab-ci.yml` already,
add the two parts to it. The job is called `stackweight` and runs in the stage `test`. To change something about it, write
it under that name in your own file:

```yaml
stackweight:
  stage: check
  tags: [home]
```

## Tags that resources must have

Each rule names one tag. Every resource that can have tags needs it:

```text
owner                         any value but an empty one
env=prod|staging              one of these values
cost-center=CC-*              a value that starts with CC-; * stands for anything
backup=daily for aws_db_*     only for these types of resources
owner for aws_*, azurerm_*    for several types
```

Types have their Terraform names in every format, so `aws_db_instance` is also an `AWS::RDS::DBInstance` in CloudFormation. The
JSON of `stackweight scan --json` names the type of each resource that is not right.

The same rules work in your terminal, before you open a pull request:

```console
$ stackweight scan --require-tag owner --require-tag "env=prod|staging for aws_instance"
...
tags to fix: shop-primary (infra/main.tf:18): no owner tag
tags to fix: api-1 and 1 more like it (infra/main.tf:6): no owner tag, env is test, not prod or staging
$ echo $?
5
```

What counts:

- The code is checked, not your account. A tag that somebody sets by hand, or that CloudFormation puts on a whole stack
  when it is deployed, isn't seen.
- `default_tags` and `default_labels` of a Terraform provider count for every resource they go on. An Auto Scaling group
  gets none of them, as on AWS.
- On Google Cloud and Kubernetes, labels are the tags. Kubernetes objects are checked too. To leave them out, name the
  types you want.
- Names and values have to match exactly. On Azure and Google Cloud, capitals in the name don't matter.
- A value that isn't known, such as a variable without one, passes `owner` but not `env=prod|staging`. When a
  resource's tags can't be read at all, it doesn't pass.
- Resources that can't have tags, such as a route or an attachment, are left out. So are other platforms, such as
  Cloudflare.

### Tags alone

Rules about tags need no server, no key and no prices. On GitHub, two inputs less are enough:

```yaml
      - uses: morpheuslord/stackweight@v<version>
        with:
          require-tags: owner
```

On GitLab, leave out `STACKWEIGHT_AGENT_URL` and the key.

## What the comment says

The example shop, with a third API server:

> ### Cost and load: $76 a month more ($4,633 to $4,709, 2%)
>
> Within all 2 limits.
>
> Every resource has the tags it needs.
>
> The largest rise is api-3 (+$493). The system now holds up to 595,862 users, up from 397,241.
>
> | A month | What | Why | Deployment |
> | ---: | --- | --- | --- |
> | +$493 | api-3 added | m6i.large server in ap-south-1 | base |
> | -$418 | 2 api servers send out less data | Internet egress: 13,609 to 9,072 GB a month | base |
> | $0.00 | 1 smaller change | | |
>
> **Load, baseline.** Holds 595,862 users, 397,241 before. Would break first: api, CPU, 34% full with 200,000 users
> at the peak.
>
> - api-3 added: helps. api, CPU, 50% to 34%
>
> Compared with scan 1 on main.

Below that, folded away, are every resource that differs and everything that has a part without a price. The last line
links to the page of the scan it was compared with.

- Over a limit, the comment names it under the heading and the build ends with exit code 5. The same goes for tags: it
  names each resource with its file and line and what is wrong. After twenty, the rest is in the log of the build.
- A deployment that can't be read is named with its file and line, and the build ends with exit code 1.
- When the comment can't be written, the build says why and goes on. Only the change decides whether it passes.
- Several projects in one repository get a comment each. They need different names in `.stackweight/project`.

## Pull requests from forks

The code in a fork is a stranger's. Never let it run beside your keys.

- **GitHub** gives a build of a fork no secrets and a token that can only read, and a build of Dependabot neither. Such a
  build checks the tags, says that nothing else was checked, and doesn't fail because of it.
- **Don't use `pull_request_target`** to get around it: it hands your keys to code nobody has looked at. `--comment` stops
  the build when it finds a fork there.
- **GitLab** runs the pipeline of a fork's merge request in the fork, without your variables. The same goes there.
- To check one all the same, look at the code first and push it to a branch of your own repository.

A name in the code can't add a link, a mention, a command or a hidden sign to the comment. A comment by somebody else
that looks like Stackweight's is left alone, so nobody can change afterwards what the build wrote.

## When there is no comment

The build prints `note: no comment, because` and the reason:

| Reason | What to do |
| --- | --- |
| `the token may not write here (403)` | GitHub: add `pull-requests: write` to the job. GitLab: the token needs `api` and Reporter |
| `GITHUB_TOKEN is not set` | Only without the action: add `GITHUB_TOKEN: ${{ github.token }}` to the `env` of the step |
| `STACKWEIGHT_COMMENT_TOKEN is not set` | Add the variable, and check that it isn't protected |
| `this build is not for a pull request` (or `merge request`) | It runs for a push. Start it on `pull_request` |
| `the pull request comes from a fork` | See above |
| `the host can't be reached` | It was tried three times. Run the build again |

## Without the action or the template

Both run one command, `stackweight ci`. It finds out by itself whether the build is for a pull request or for the main
branch. In a build of your own, install Stackweight, set `STACKWEIGHT_AGENT_URL` and `STACKWEIGHT_AGENT_KEY`, and run:

```sh
stackweight ci --fail-if "cost>+10%" --require-tag owner
```

To post the text yourself, for example on another host, use `stackweight scan --markdown comment.md`.
[In a build](agent.md#in-a-build) shows the steps one by one.

## Next

- [In a build](agent.md#in-a-build): the variables a build takes
- [Compare two versions](compare.md): limits, and two copies of the code without a project
- [`stackweight load --check`](load.md#in-a-pipeline): stop a change that breaks at any hour of a day

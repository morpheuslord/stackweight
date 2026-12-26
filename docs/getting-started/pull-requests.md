# Comment on pull requests

A build can write what a change costs, and why, on the pull request it runs for. There is one comment. Every later
build changes it instead of adding another. A [limit](compare.md#in-a-build-with-a-project) turns the check red.

It works from your build alone: the build's own token writes the comment. Your Stackweight server needs no access
to your repository, and never gets any.

## Before you start

1. The repository is a Stackweight project with a scan of the main branch on your server.
   [Scan from your terminal](agent.md) takes five minutes.
2. `.stackweight/project` and `.stackweight/load` are in git.
3. In the web app, open the project's **History**, then **Agent**. Under **Agent keys**, choose **New key** and tick
   **Read results** as well as **Send scans**. The same page has the files below with your server's address in them.
4. The build can reach your server. A server at home that only your own network sees needs a runner in that
   network, or a public address.

## GitHub

Keep the key as a repository secret named `STACKWEIGHT_AGENT_KEY`, under **Settings > Secrets and variables >
Actions**. Then add this file and change the address:

```yaml title=".github/workflows/stackweight.yml"
name: Stackweight

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: stackweight-${{ github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

env:
  STACKWEIGHT_AGENT_URL: https://sw.example.com

jobs:
  check:
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - run: python -m pip install "stackweight==<version>"
      - name: Cost and load of this change
        env:
          STACKWEIGHT_AGENT_KEY: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
          GITHUB_TOKEN: ${{ github.token }}
        run: stackweight scan --comment --fail-if "cost>+10%" --fail-if "users<100000"

  record:
    if: github.event_name == 'push'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0
        with:
          python-version: "3.13"
      - run: python -m pip install "stackweight==<version>"
      - name: Record it
        env:
          STACKWEIGHT_AGENT_KEY: ${{ secrets.STACKWEIGHT_AGENT_KEY }}
          MESSAGE: ${{ github.event.head_commit.message }}
        run: stackweight push --commit -m "$MESSAGE"
```

`check` compares a pull request with the newest scan. `record` adds the scan after the merge, so that the next pull
request is compared with it. To keep a change from being merged over a limit, make `check` a required check in the
rules of your main branch.

There is no token to make: `github.token` is there in every build, and `pull-requests: write` lets this one job
comment. The same text is on the summary page of the build.

## GitLab

GitLab's own job token can read comments but not write them, so make a token once:

1. In the project, open **Settings > Access tokens**. Make one with the role **Reporter** and the scope **api**.
2. Under **Settings > CI/CD > Variables**, add it as `STACKWEIGHT_COMMENT_TOKEN`, masked.
3. Add the key as `STACKWEIGHT_AGENT_KEY`, masked too.

Leave **Protect variable** off for both, or builds of merge requests don't get them.

```yaml title=".gitlab-ci.yml"
.stackweight:
  image: python:3.13-slim
  variables:
    STACKWEIGHT_AGENT_URL: https://sw.example.com
  before_script:
    - python -m pip install "stackweight==<version>"

check:
  extends: .stackweight
  interruptible: true
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  script:
    - stackweight scan --comment --fail-if "cost>+10%" --fail-if "users<100000"

record:
  extends: .stackweight
  rules:
    - if: $CI_COMMIT_BRANCH == $CI_DEFAULT_BRANCH
  script:
    - stackweight push --commit -m "$CI_COMMIT_TITLE"
```

It works on gitlab.com and on a GitLab of your own. If the project has a `.gitlab-ci.yml`
already, add the three parts to it.

## What the comment says

The example shop, with a third API server:

> ### Cost and load: $76 a month more ($4,633 to $4,709, 2%)
>
> Within all 2 limits.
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

- Over a limit, the comment names it under the heading and the build ends with exit code 5.
- A deployment that can't be read is named with its file and line, and the build ends with exit code 1.
- When the comment can't be written, the build says why and goes on. Only the change decides whether it passes.
- Several projects in one repository get a comment each. They need different names in `.stackweight/project`.

## Pull requests from forks

The code in a fork is a stranger's. Never let it run beside your keys.

- **GitHub** gives a build of a fork no secrets and a token that can only read. The file above leaves such builds out.
- **Don't use `pull_request_target`** to get around it: it hands your keys to code nobody has looked at. `--comment` stops
  the build when it finds a fork there.
- **GitLab** runs the pipeline of a fork's merge request in the fork, without your variables.
- To check one all the same, look at the code first and push it to a branch of your own repository.

A name in the code can't add a link, a mention, a command or a hidden sign to the comment. A comment by somebody else
that looks like Stackweight's is left alone, so nobody can change afterwards what the build wrote.

## When there is no comment

The build prints `note: no comment, because` and the reason:

| Reason | What to do |
| --- | --- |
| `the token may not write here (403)` | GitHub: add `pull-requests: write` to the job. GitLab: the token needs `api` and Reporter |
| `GITHUB_TOKEN is not set` | Add `GITHUB_TOKEN: ${{ github.token }}` to the `env` of the step |
| `STACKWEIGHT_COMMENT_TOKEN is not set` | Add the variable, and check that it isn't protected |
| `this build is not for a pull request` (or `merge request`) | It runs for a push. Start it on `pull_request` |
| `the pull request comes from a fork` | See above |
| `the host can't be reached` | It was tried three times. Run the build again |

To post the text yourself, for example on another host, write it to a file with `--markdown comment.md`.

## Next

- [In a build](agent.md#in-a-build): the variables a build takes
- [Compare two versions](compare.md): limits, and two copies of the code without a project
- [`stackweight load --check`](load.md#in-a-pipeline): stop a change that breaks at any hour of a day

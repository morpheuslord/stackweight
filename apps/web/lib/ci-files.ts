/**
 * The files that make a build comment on pull requests. They are the ones of the guide
 * (docs/getting-started/pull-requests.md) with this server's address; a test compares them.
 */
export interface CiFile {
  id: "github" | "gitlab";
  title: string;
  path: string;
  /** What to do besides adding the file. */
  steps: string[];
  text: (origin: string) => string;
}

export const CI_FILES: CiFile[] = [
  {
    id: "github",
    title: "GitHub",
    path: ".github/workflows/stackweight.yml",
    steps: [
      "Make a key below that may read results.",
      "Save it as the repository secret STACKWEIGHT_AGENT_KEY.",
      "Add this file. GitHub gives the build its own token for the comment.",
    ],
    text: (origin) => `name: Stackweight

on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: stackweight-\${{ github.ref }}
  cancel-in-progress: \${{ github.event_name == 'pull_request' }}

env:
  STACKWEIGHT_AGENT_URL: ${origin}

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
          STACKWEIGHT_AGENT_KEY: \${{ secrets.STACKWEIGHT_AGENT_KEY }}
          GITHUB_TOKEN: \${{ github.token }}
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
          STACKWEIGHT_AGENT_KEY: \${{ secrets.STACKWEIGHT_AGENT_KEY }}
          MESSAGE: \${{ github.event.head_commit.message }}
        run: stackweight push --commit -m "$MESSAGE"
`,
  },
  {
    id: "gitlab",
    title: "GitLab",
    path: ".gitlab-ci.yml",
    steps: [
      "Make a key below that may read results.",
      "Save it as the masked variable STACKWEIGHT_AGENT_KEY.",
      "Make a project access token with the role Reporter and the scope api. Save it as the masked variable STACKWEIGHT_COMMENT_TOKEN.",
      "Add this file.",
    ],
    text: (origin) => `.stackweight:
  image: python:3.13-slim
  variables:
    STACKWEIGHT_AGENT_URL: ${origin}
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
`,
  },
];

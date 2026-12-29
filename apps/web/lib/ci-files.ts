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
      "Add this file and change the limits and the tags to yours. GitHub gives the build its own token for the comment.",
    ],
    text: (origin) => `name: Stackweight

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
          server: ${origin}
          key: \${{ secrets.STACKWEIGHT_AGENT_KEY }}
          fail-if: |
            cost>+10%
            users<100000
          require-tags: |
            owner
            env=prod|staging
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
      "Add this file and change the limits and the tags to yours.",
    ],
    text: (origin) => `include:
  - remote: https://raw.githubusercontent.com/morpheuslord/stackweight/v<version>/ci/gitlab.yml

variables:
  STACKWEIGHT_AGENT_URL: ${origin}
  STACKWEIGHT_FAIL_IF: "cost>+10%; users<100000"
  STACKWEIGHT_REQUIRE_TAGS: "owner; env=prod|staging"
`,
  },
];

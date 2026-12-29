# Contributing to Stackweight

Thanks for taking the time to help. This guide covers how to set up a development
environment, the rules every change follows, and how changes get merged.

## Ways to contribute

- Report bugs and request features through GitHub issues. Include the Stackweight version,
  what you ran, what you expected and what happened.
- Report a price that is wrong or missing with the
  [form for it](https://github.com/morpheuslord/stackweight/issues/new?template=wrong_price.yml). A program checks it within
  minutes. To bring the fix as well, see [how to fix a price](https://morpheuslord.github.io/stackweight/catalog/fix-a-price/).
- Compare Stackweight with [your own bill](https://morpheuslord.github.io/stackweight/benchmarks/take-part/).
- Add catalog content: cost models, provider defaults, hidden-cost rules and benchmark entries.
  See `docs/catalog/CONTRIBUTING-CATALOG.md`. Every entry needs a source URL.
- Fix bugs or build features. For anything larger than a small fix, open an issue first so
  we can agree on the approach.
- Report security problems privately, as described in `SECURITY.md`. Never in a public issue.

## Development setup

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Node.js 24 (22.12 or newer works) with pnpm
(for the web app), and Docker (for server integration tests and the compose stack).

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
git config core.hooksPath .githooks      # checks every commit and push, see below
```

The hooks run ruff, Pylint, mypy, file checks and the commit message check on a commit, and scan for secrets on a commit and
again on a push, with the Gitleaks that CI uses. `uv run pre-commit install` in place of the second command sets up the
same checks; it refuses while `core.hooksPath` is set.

Run the checks:

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
git ls-files -z '*.py' | xargs -0 uv run --isolated --only-group pylint pylint --score=n
uv run mypy packages/core/src apps/server/src
```

A pull request also fails when one of Codacy's tools (Bandit, Pylint, ESLint, Lizard, markdownlint)
reports anything. The log of its `analyse` job lists the findings. Fix them; turn a rule off only
where it is wrong, and write down why.

Web app (from `apps/web`): `pnpm install`, `pnpm lint`, `pnpm typecheck`, `pnpm test`, and
`pnpm e2e` for the Playwright and accessibility checks in mock mode. Playwright needs
Chromium once: `pnpm exec playwright install --with-deps chromium`.

### End-to-end tests against the compose stack

`tools/ci/compose-e2e.sh` runs what the `End-to-end` workflow runs: it starts every compose
service under the project name `stackweight-e2e` (Caddy on `https://localhost:19443`),
creates two instance administrators, runs the agent smoke test (`stackweight agent scan` of
the dating-app fixture with an agent key made through the API), then the Playwright
`stack` project (`stack-smoke`, `rbac` and `history-live` in `tests/e2e`), and
removes the stack again. Build the images with one shared tag first:

```sh
docker build -f docker/server.Dockerfile -t stackweight-server:e2e .
docker build -f docker/web.Dockerfile -t stackweight-web:e2e .
(cd apps/web && pnpm install)
tools/ci/compose-e2e.sh stackweight-server:e2e stackweight-web:e2e
```

Without Chromium, `E2E_SKIP_PLAYWRIGHT=1` stops after the agent smoke test, and
`E2E_PLAYWRIGHT_ARGS="--grep @api"` runs only the tests that call the API with each role,
which need no browser. `E2E_KEEP=1` leaves the stack running for a look afterwards;
remove it with `docker compose --project-name stackweight-e2e down --volumes`. To run the
specs against a stack you started yourself, set `STACKWEIGHT_E2E_BASE_URL`,
`STACKWEIGHT_E2E_EMAIL` (an administrator without an organisation, for the smoke test),
`STACKWEIGHT_E2E_RBAC_EMAIL` (a second administrator) and `STACKWEIGHT_E2E_PASSWORD` (theirs),
then `pnpm exec playwright test --project=stack` from `apps/web`.

After a change to the server's API, regenerate the OpenAPI document and the web app's types;
`pnpm check:api` fails when they are out of date:

```sh
uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json
cd apps/web && pnpm gen:api
```

Documentation: `NO_MKDOCS_2_WARNING=1 uv run --group docs mkdocs build --strict`.

## Rules for every change

### Honesty

- Never claim something works without running the command that proves it.
- No placeholder logic that looks real. No hard-coded prices, capacities or benchmark numbers
  in production code paths. Test fixtures live under `tests/` and are named as fixtures.
- When the code cannot know a value, it returns `Unknown` with a reason. It does not guess,
  default silently or drop the item.
- A skipped test, a disabled check or a `# type: ignore` needs a reason in a comment.

### Design

- Small interfaces (`typing.Protocol` or abstract base classes); callers depend on the
  interface. Composition over inheritance. Constructor injection, no module-level state.
- Configuration comes in through one `Settings` object, never from `os.environ` deep in the code.
- Pure functions for calculation; I/O at the edges.
- Typed errors derived from `StackweightError`. No bare `except:`.

### Python

- `ruff format` and `ruff check` clean, `mypy --strict` clean, Pydantic v2 models at every
  external boundary.
- `structlog` JSON logging. Never log secrets, tokens, passwords, file contents or full payloads.
- Docstrings on public classes and functions that say what they do, not what they are called.

### TypeScript

- `strict` and `noUncheckedIndexedAccess` on. ESLint and Prettier clean.
- Data fetching through TanStack Query and the generated API client; no hand-written fetches.

### Tests

- Write the test first and watch it fail.
- Coverage floors: 90 percent lines for `packages/core`, 85 percent for `apps/server`.
- Every API endpoint is tested with an unauthenticated caller, a caller from another
  organisation and a caller with the minimum permission.
- No test reaches the internet. Pricing fetchers run against recorded responses.

### Security

- Treat every uploaded file and every agent payload as hostile. Validate input at the boundary.
- Parameterised SQL only.
- New dependencies need a reason in the commit message, an active maintenance history and a
  licence compatible with Apache 2.0. Run `pip-audit` (Python) or `pnpm audit` (web) first.
- Never commit secrets, real keys or real customer stacks. Gitleaks runs on every commit, every push and in CI.
- A test that needs a password, key or token builds it when it runs: `made_up("swk_")` from
  `packages/core/tests/support/made_up.py`. Text that only looks like a secret stops the scan like a real one, and
  `gitleaks:allow` or a line in `.gitleaksignore` hides the next real one in that place.

### Writing

- Plain, direct sentences. Sentence-case headings. UI buttons start with a verb.
- Docs describe what the software does today. Planned features are labelled as planned.

## Commits

- Conventional commit messages: `feat:`, `fix:`, `test:`, `refactor:`, `docs:`, `build:`,
  `ci:`, `chore:`, `perf:`, `revert:`, with an optional scope such as `feat(core): ...`.
- One logical change per commit.
- No co-author trailers or tool attribution lines. The `commit-msg` hook in `.githooks/`
  rejects them, and rejects messages that are not conventional.
- Sign your commits (`git config commit.gpgsign true` with a GPG or SSH signing key).

## Pull requests

- Keep pull requests focused and describe what changed and how you tested it.
- CI must pass: lint, type checks, tests with coverage floors, and the security scans.
- A maintainer reviews every pull request before it is merged.
- Changes to code go to `main` through a pull request, the maintainer's own too, and only when every
  check on it is green. Small corrections to the docs may go there directly.

## Code of conduct

Everyone taking part follows the [code of conduct](https://github.com/morpheuslord/stackweight/blob/main/CODE_OF_CONDUCT.md).

# Stackweight web app

The Stackweight front end: sign-in, invitations, account, organisation and instance administration,
projects, the scan workspace (diagram, lenses, inspector, drivers, load over time, charts, coverage),
the history of scans with comparisons, branches and merges, deployments, request flow, load versions,
the definitions editor, benchmarks, and project access and agent keys. Next.js App Router, React, TypeScript, Tailwind CSS,
TanStack Query, React Flow with ELK, and Apache ECharts.

The visual direction and the design tokens are described in [DESIGN.md](DESIGN.md).

`docs/getting-started/web.md` and `docs/getting-started/history.md` explain every screen to its users,
and list the paths. The first one ends with what a developer needs: running the app against a server,
sessions, the security headers, the API layer and mock mode.

## Run it

Run from `apps/web` with Node 24 and pnpm 10.

```sh
pnpm install --frozen-lockfile
NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev
```

Open `http://localhost:3000` and sign in with any email and the password
`correct horse battery staple`. An email that starts with `totp@` gets the code step; the code is
`246810`.

For a server on another port, set its address instead, and the dev server forwards `/api` there. Set the
server's `PUBLIC_BASE_URL` to `http://localhost:3000`:

```sh
STACKWEIGHT_API_URL=http://localhost:8000 pnpm dev
```

## Data

Every screen calls the Stackweight server through a typed openapi-fetch client
(`lib/api/client.ts`).

With `NEXT_PUBLIC_STACKWEIGHT_MOCK=1` every query is answered from fixtures in `lib/mocks`: a
dating-app stack on AWS (load balancer, three API instances over two zones, a Multi-AZ
PostgreSQL database with its standby, S3 behind CloudFront, a NAT gateway, security groups
and log groups) and a mock evaluator that scales fixture amounts with the drivers so the
workspace responds to edits. Every screen shows a "Mock data" label.

Components never fetch. They use the hooks in `lib/api/hooks`, which call the single
`ApiSource` in `lib/api/source.ts`: the HTTP source in `lib/api/http-source.ts`, or the mock
source. The server's OpenAPI types are imported in one place, `lib/api/paths.ts`.

Mock mode shows how a screen looks, not what the server answers: check a change that reads new
data against a server too.

## Commands

| Command                                              | What it does                                                             |
| ---------------------------------------------------- | ------------------------------------------------------------------------ |
| `pnpm install --frozen-lockfile`                     | Install the pinned dependencies                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev`            | Development server with fixture data                                     |
| `STACKWEIGHT_API_URL=http://localhost:8000 pnpm dev` | Development server against a local Stackweight server                    |
| `pnpm lint`                                          | ESLint (Next.js and typescript-eslint strict, type-checked) and Prettier |
| `pnpm format`                                        | Prettier, writing its changes                                            |
| `pnpm typecheck`                                     | `tsc --noEmit`                                                           |
| `pnpm gen:api`                                       | Writes `lib/api/schema.d.ts` from the server's OpenAPI export            |
| `pnpm check:api`                                     | Fails when that file is out of date                                      |
| `pnpm test`                                          | Vitest unit and component tests                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm build`          | Production build                                                         |
| `pnpm e2e`                                           | Playwright end-to-end and axe checks against `next start` in mock mode   |
| `pnpm screenshots`                                   | Writes the main screens to `docs/assets/screenshots/*.png`               |

`tsc` is TypeScript 7 (`@typescript/native` in `package.json`). typescript-eslint still needs the programming
interface of version 6, so the package named `typescript` is TypeScript 6, for the lint rules only.

CI runs install, lint, typecheck, unit tests, `pnpm audit --prod --audit-level high` and
the build. The `End-to-end` workflow runs the Playwright suites in mock mode, and the
`stack` project (`stack-smoke`, `rbac` and `history-live` in `tests/e2e`) against the
compose stack through `tools/ci/compose-e2e.sh`; CONTRIBUTING.md says how to run both
locally.

## Screenshots

`pnpm screenshots` captures sign-in, projects, project home, the history, comparisons, branches,
deployments, request flow, load versions, the agent page, the scan workspace with each lens and
view, the inspector, the charts dock, the coverage drawer, definitions, benchmarks, access
settings and instance administration at 1440 by 900, in light and dark, into
`docs/assets/screenshots/` at the repository root. docs/getting-started/web.md shows how
to run it from the Playwright container image where no browser can be installed.

## Layout

| Path                                                         | Contents                                                                                                                                                                                                                                                                               |
| ------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `app/(auth)/`                                                | Routes without the app's header: the landing page, sign-in and its code step, invitations, forgotten and new passwords                                                                                                                                                                 |
| `app/(app)/`                                                 | Routes of a signed-in person: `account`, `activate`, `admin`, `[org]/` (projects, members, teams, invitations, audit, settings) and `[org]/p/[project]/` (overview, scans, compare, branches, deployments, load, definitions, resource, agent, benchmarks, coverage, access, settings) |
| `components/ui/`                                             | Presentational primitives (button, field, meter, tabs, drawer and so on)                                                                                                                                                                                                               |
| `components/*/`                                              | Screen parts, a folder for each: diagram, inspector, drivers, overtime, charts, coverage, scenarios, history, compare, deployments, load, definitions, agent, settings, org, admin and so on                                                                                           |
| `lib/api/`                                                   | The openapi-fetch client, the HTTP and mock data sources, API types, query hooks                                                                                                                                                                                                       |
| `lib/lenses/`, `lib/diagram/`, `lib/charts/`, `lib/history/` | Pure logic: lens styling, grouping and layout, chart adapters, the history's lines and request flow                                                                                                                                                                                    |
| `lib/definitions/`                                           | The YAML document model shared by the definitions form and script                                                                                                                                                                                                                      |
| `lib/mocks/`                                                 | Fixtures and the mock evaluator (mock mode only)                                                                                                                                                                                                                                       |
| `proxy.ts`                                                   | The sign-in redirect and the Content-Security-Policy                                                                                                                                                                                                                                   |
| `styles/tokens.css`                                          | Design tokens for light and dark themes                                                                                                                                                                                                                                                |
| `tests/unit`, `tests/e2e`                                    | Vitest and Playwright                                                                                                                                                                                                                                                                  |

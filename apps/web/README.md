# Stackweight web app

The Stackweight front end: sign-in, invitations, account and organisation settings, projects, project home, the scan workspace (diagram,
lenses, inspector, drivers, charts, coverage and unknowns), the definitions editor, and
project access and agent keys. Next.js App Router, React, TypeScript, Tailwind CSS,
TanStack Query, React Flow with ELK, and Apache ECharts.

The visual direction and the design tokens are described in [DESIGN.md](DESIGN.md).

## Status

Sign-in (password, TOTP, single sign-on), invitations, account settings, organisations,
members, teams, the audit log, projects, access grants, agent keys, scans, the workspace,
scenarios, definitions and benchmarks call the Stackweight server through a typed
openapi-fetch client (`lib/api/client.ts`). Only the instance user list still needs mock
mode. The documentation page `docs/getting-started/web.md` lists which screen uses what.

With `NEXT_PUBLIC_STACKWEIGHT_MOCK=1` every query is answered from fixtures in `lib/mocks`: a
dating-app stack on AWS (load balancer, three API instances over two zones, a Multi-AZ
PostgreSQL database with its standby, S3 behind CloudFront, a NAT gateway, security groups
and log groups) and a mock evaluator that scales fixture amounts with the drivers so the
workspace responds to edits. Every screen shows a "Mock data" label.

Components never fetch. They use the hooks in `lib/api/hooks`, which call the single
`ApiSource` in `lib/api/source.ts`: the HTTP source in `lib/api/http-source.ts`, or the mock
source. The server's OpenAPI types are imported in one place, `lib/api/paths.ts`.

For `pnpm dev` against a server on another port, set `STACKWEIGHT_API_URL` (for example
`http://localhost:8000`) and the dev server forwards `/api` there.

In mock mode, sign in with any email and the password `correct horse battery staple`. An
email that starts with `totp@` gets the code step; the code is `246810`.

## Commands

Run from `apps/web` with Node 24 and pnpm 10.

| Command                                              | What it does                                                             |
| ---------------------------------------------------- | ------------------------------------------------------------------------ |
| `pnpm install --frozen-lockfile`                     | Install the pinned dependencies                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev`            | Development server with fixture data                                     |
| `STACKWEIGHT_API_URL=http://localhost:8000 pnpm dev` | Development server against a local Stackweight server                    |
| `pnpm lint`                                          | ESLint (Next.js and typescript-eslint strict, type-checked) and Prettier |
| `pnpm typecheck`                                     | `tsc --noEmit`                                                           |
| `pnpm test`                                          | Vitest unit and component tests                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm build`          | Production build                                                         |
| `pnpm e2e`                                           | Playwright end-to-end and axe checks against `next start` in mock mode   |
| `pnpm screenshots`                                   | Writes the main screens to `docs/assets/screenshots/*.png`               |

CI runs install, lint, typecheck, unit tests, `pnpm audit --prod --audit-level high` and
the build. The `End-to-end` workflow runs the Playwright suites in mock mode, and the
`stack` project (`tests/e2e/stack-smoke.spec.ts` and `tests/e2e/rbac.spec.ts`) against the
compose stack through `tools/ci/compose-e2e.sh`; CONTRIBUTING.md says how to run both
locally.

## Screenshots

`pnpm screenshots` captures sign-in, projects, project home, the scan workspace with each
lens, the inspector, the charts dock, the coverage drawer, definitions, benchmarks, access
settings and instance administration at 1440 by 900, in light and dark, into
`docs/assets/screenshots/` at the repository root. docs/getting-started/web.md shows how
to run it from the Playwright container image where no browser can be installed.

## Layout

| Path                                         | Contents                                                                                                                                                                                        |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `app/`                                       | Routes: `(auth)/sign-in`, `(auth)/invite/[token]`, `(app)/account`, `(app)/[org]/projects`, `(app)/[org]/settings`, `(app)/[org]/p/[project]` and its `scans/[scan]`, `definitions`, `settings` |
| `components/ui/`                             | Presentational primitives (button, field, meter, tabs, drawer and so on)                                                                                                                        |
| `components/*/`                              | Screen parts: diagram, inspector, drivers, charts, coverage, definitions, settings                                                                                                              |
| `lib/api/`                                   | The openapi-fetch client, the HTTP and mock data sources, API types, query hooks                                                                                                                |
| `lib/lenses/`, `lib/diagram/`, `lib/charts/` | Pure logic: lens styling, grouping and layout, chart adapters                                                                                                                                   |
| `lib/definitions/`                           | The YAML document model shared by the definitions form and script                                                                                                                               |
| `lib/mocks/`                                 | Fixtures and the mock evaluator (mock mode only)                                                                                                                                                |
| `styles/tokens.css`                          | Design tokens for light and dark themes                                                                                                                                                         |
| `tests/unit`, `tests/e2e`                    | Vitest and Playwright                                                                                                                                                                           |

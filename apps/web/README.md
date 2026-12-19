# Stackweight web app

The Stackweight front end: sign-in, projects, project home, the scan workspace (diagram,
lenses, inspector, drivers, charts, coverage and unknowns), the definitions editor, and
project access and agent keys. Next.js App Router, React, TypeScript, Tailwind CSS,
TanStack Query, React Flow with ELK, and Apache ECharts.

The visual direction and the design tokens are described in [DESIGN.md](DESIGN.md).

## Status: mock mode

The web app is not connected to the Stackweight server yet. With
`NEXT_PUBLIC_STACKWEIGHT_MOCK=1` every query is answered from fixtures in `lib/mocks`: a
dating-app stack on AWS (load balancer, three API instances over two zones, a Multi-AZ
PostgreSQL database with its standby, S3 behind CloudFront, a NAT gateway, security groups
and log groups) and a mock evaluator that scales fixture amounts with the drivers so the
workspace responds to edits. Every screen shows a "Mock data" label. Without the flag,
queries fail with a message that says the API client is not wired.

Components never fetch. They use the hooks in `lib/api/hooks`, which call the single
`ApiSource` in `lib/api/source.ts`. When the server publishes its OpenAPI document, the
generated openapi-fetch client implements `ApiSource` there and the hand-written shapes in
`lib/api/types.ts` give way to the generated ones.

In mock mode, sign in with any email and the password `correct horse battery staple`. An
email that starts with `totp@` gets the code step; the code is `246810`.

## Commands

Run from `apps/web` with Node 22 and pnpm 10.

| Command                                     | What it does                                                             |
| ------------------------------------------- | ------------------------------------------------------------------------ |
| `pnpm install --frozen-lockfile`            | Install the pinned dependencies                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm dev`   | Development server with fixture data                                     |
| `pnpm lint`                                 | ESLint (Next.js and typescript-eslint strict, type-checked) and Prettier |
| `pnpm typecheck`                            | `tsc --noEmit`                                                           |
| `pnpm test`                                 | Vitest unit and component tests                                          |
| `NEXT_PUBLIC_STACKWEIGHT_MOCK=1 pnpm build` | Production build                                                         |
| `pnpm e2e`                                  | Playwright end-to-end and axe checks against `next start` in mock mode   |
| `pnpm screenshots`                          | Writes the main screens to `docs/screenshots/*.png`                      |

CI runs install, lint, typecheck, unit tests, `pnpm audit --prod --audit-level high` and
the build. The Playwright suites are not in CI yet: the full set is meant to run against
the compose stack with the real server, which arrives with the deployment work.

## Screenshots

`pnpm screenshots` captures sign-in, projects, project home, the scan workspace in light
and dark, the coverage drawer, definitions, and access settings at 1440 by 900. They are
not committed yet: the environment this app was built in has no browser to run Playwright.

## Layout

| Path                                         | Contents                                                                                                                      |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| `app/`                                       | Routes: `(auth)/sign-in`, `(app)/[org]/projects`, `(app)/[org]/p/[project]` and its `scans/[scan]`, `definitions`, `settings` |
| `components/ui/`                             | Presentational primitives (button, field, meter, tabs, drawer and so on)                                                      |
| `components/*/`                              | Screen parts: diagram, inspector, drivers, charts, coverage, definitions, settings                                            |
| `lib/api/`                                   | API types, the data source, query hooks                                                                                       |
| `lib/lenses/`, `lib/diagram/`, `lib/charts/` | Pure logic: lens styling, grouping and layout, chart adapters                                                                 |
| `lib/definitions/`                           | The YAML document model shared by the definitions form and script                                                             |
| `lib/mocks/`                                 | Fixtures and the mock evaluator (mock mode only)                                                                              |
| `styles/tokens.css`                          | Design tokens for light and dark themes                                                                                       |
| `tests/unit`, `tests/e2e`                    | Vitest and Playwright                                                                                                         |

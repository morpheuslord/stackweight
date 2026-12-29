<!-- For a wrong or missing price, use the template for it: add ?expand=1&template=price_fix.md to the end of
     this page's address. https://morpheuslord.github.io/stackweight/catalog/fix-a-price/ says what goes in. -->

## What this changes

<!-- What the change does and why. Link the issue it closes, for example "Closes #12". -->

## How I tested it

<!-- Commands you ran and their results. New behaviour needs new tests. -->

## Checklist

- [ ] Tests added or updated, and `uv run pytest` passes
- [ ] `uv run ruff check .`, `uv run ruff format --check .`, Pylint and `uv run mypy packages/core/src apps/server/src` pass
- [ ] For web changes: `pnpm lint`, `pnpm typecheck`, `pnpm test` and `pnpm build` pass in `apps/web`
- [ ] Docs, `CHANGELOG.md` and `.env.example` updated where the change affects them
- [ ] No secrets, real keys or real customer stacks in the change
- [ ] New dependencies are explained in the commit message and have a compatible licence
- [ ] Commits follow the conventional commit format and are signed

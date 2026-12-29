## Which price

<!-- The resource type and the charge, what it was and what it is now. Link the report: "Closes #12". -->

## What was wrong

<!-- One of: the wrong row of the price list (match), the wrong amount of it (unit), or a charge that is
     missing, too many or counted another way by the provider (model). Then the cause in a sentence. -->

## Proof

<!-- The correction file in packages/core/tests/corrections/ holds the case, the provider's page and the
     rows of the official list. Paste what this prints:
     uv run stackweight report fix packages/core/tests/corrections/YOUR-FILE.yaml --official -->

```text

```

## Checklist

- [ ] The fix is in the catalog or the engine and holds for everybody. It is not a price written into a file.
- [ ] The correction file is there, and its page is the provider's own
- [ ] `uv run stackweight catalog validate` and `uv run pytest packages/core/tests/catalog packages/core/tests/realism packages/core/tests/reports` pass
- [ ] Nothing in the change names an account, a customer or a real stack, and there are no secrets
- [ ] `CHANGELOG.md` has a line under Unreleased

# Report a wrong price

When Stackweight shows another price than the provider, or none where there is one, report it on GitHub. A program
checks the report within minutes, and a confirmed one can be fixed straight from it.

| You have | Use |
| --- | --- |
| A price that is wrong or missing | [The price form](https://github.com/morpheuslord/stackweight/issues/new?template=wrong_price.yml) |
| The fix for it | [How to fix a price](fix-a-price.md) |
| A whole bill to compare with | [Compare with a real bill](../benchmarks/take-part.md) |
| A security problem | [Report it in private](../project/security.md), never in an issue |

Rule out two things first. Prices change: [get them again](../getting-started/estimate.md#price-snapshots) if your price
file is weeks old. A charge that says `unknown_input` waits for a figure from you, not for a fix: see
[usage figures](../getting-started/estimate.md).

## Let the command write it

```bash
stackweight report price shop --resource aws_db_instance.main --charge storage --prices aws.jsonl.gz
```

`--resource` and `--charge` are the names in the RESOURCE and COMPONENT columns of `stackweight estimate`. The command
prints the report, then an address that opens the form with the answers in it. You add the provider's price and its
page, read it all, and send it yourself. The command sends nothing.

It takes only the settings that the price was worked out from, and of those only numbers, choices, and names that the
provider itself gave, such as `db.t4g.medium`:

- your name for the resource becomes `this`;
- names, tags, domains, ids, ARNs, account numbers, scripts and secrets are left out, and a note says which settings
  that was;
- it prices the settings that are left on their own, and tells you when they give another figure than your
  stack. Then a setting that matters was left out, and you can add it by hand.

You can also answer the form by hand. Write settings with Terraform's names, one on
each line, whatever your code is written in.

## What happens to a report

1. **It is checked.** The program builds the resource again from the answers, reads the part of the provider's official
   price list that it needs, and writes what it found as a comment, with a label.
2. **You can correct it.** Edit the issue, and it is checked again. The comment is replaced, not added to.
3. **A person decides** where a program can't, and the fix goes in with a file that stays as a test.

| Label | What it means | What comes next |
| --- | --- | --- |
| `price: confirmed` | Stackweight has no price for something the provider charges for | A fix |
| `price: reproduced` | Stackweight gives the figure in the report, and the provider's page says another | A person settles which price fits the resource. If the list has the other price for the same kind of product, the comment shows those rows |
| `price: not reproduced` | The settings give another figure than the one reported, or the provider's figure by now | You add the setting that is missing, or update |
| `price: needs more` | Something is missing. The comment names it | You edit the report |
| `price: needs a person` | The list could not be read, or Stackweight counts the resource as free | A maintainer looks |

*Reproduced* is not yet *wrong*. A price list often has both figures, for two things that look alike: a standard and a
high resolution alarm, one zone and two. That is why a person looks before anything changes.

The comment on a confirmed or reproduced report also has a correction file to start a fix from.

### What the check does not do

- **Google Cloud**: its price list needs a key, and the check on GitHub has none. The report gets `price: needs a
  person`. With a key of your own, `stackweight report check` does it on your machine.
- Discounts, savings plans, free allowances and taxes are left out. Prices are public list prices in US dollars.
- It never opens an address from a report. The provider's page is for the person who reads it.

## Check a report yourself

Save the text of the issue in a file:

```bash
stackweight report check report.md
```

`--fix FILE` writes the correction file as well. See the
[command-line reference](../reference/cli.md#stackweight-report-check).

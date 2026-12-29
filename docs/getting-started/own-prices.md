# Enter your own prices

Some things have no price in a public list: a service sold by a partner, a rate from your contract, a charge that the
provider prints only on a page. Stackweight then says "no price" and leaves the charge out of the total. Enter the price
yourself, and every estimate of the project uses it.

An own price

- fills in what has no price. It takes the place of a pulled price only where you say so.
- is marked as yours on every line that uses it, with where it comes from, who entered it and when.
- stays as it is when prices are pulled. Only a person changes it.
- is what you pay: the project's discounts take nothing more off it. Credits still pay for it.

## In the app

Select the resource on the diagram. A line without a price, or a resource without any, has **Enter a price**. Give

- the amount and its currency. For anything but US dollars, also how many units of it a dollar is.
- the unit. For one charge it is the unit of the line. For a whole resource it is an hour or a month.
- where the price comes from. The next person needs it to check the figure.

You can limit a price to the region of the resource. On a line that has a pulled price, open **Price used** and choose
**Use my own price**.

The project settings list all own prices of the project, to add, change and remove them. This needs the permission to
change the project's settings, which maintainers have; everyone else sees whose price a line uses. Instance administrators
see the own prices of all projects under **Administration > Prices**. Every change is in the audit log.

## In a file

The command line takes them from the [adjustments file](estimate.md#adjustments):

```yaml
own_prices:
  - type: azurerm_route_server        # the whole resource
    amount: 0.45
    unit: hour
    note: Route Server page, read on 29 December
  - type: aws_instance                # one charge of a type
    component: instance_hours
    region: eu-west-1
    amount: 0.021
    unit: hour
    note: our agreement of 2026
    replaces: true
  - type: azurerm_datadog_monitor
    amount: 180
    unit: month
    currency: EUR
    usd_rate: 0.9
    note: offer of 3 December
```

```sh
stackweight estimate ./infra --prices aws.jsonl.gz --adjustments adjustments.yaml
```

| Field | Meaning |
| --- | --- |
| `type` | The resource type |
| `component` | The charge, by the name in the second column of the table. Leave it out for the whole resource |
| `region` | The only region it holds in. Leave it out for every region |
| `amount`, `per`, `unit` | The price for `per` units, 1 unless given: `amount: 3.5`, `per: 1000000` is $3.50 per million |
| `currency`, `usd_rate` | The currency, USD unless given, and how many units of it a dollar is |
| `note` | Where the price comes from |
| `replaces` | `true` uses it in place of a pulled price as well |

The figures above are examples. The table ends with the own prices it used:

```text
Your own prices:
  azurerm_route_server.hub own_price: 0.45 USD per hour (Route Server page, read on 29 December)
```

## What it does not do

- The unit has to be the one of the line. A price for another unit is not converted: the line stays without a price.
- A charge whose amount is not known stays so. Give the [usage figure](estimate.md#give-your-own) as well.
- Charges for traffic and other hidden costs keep the pulled price.
- An own price has one rate. For prices that fall with volume, enter the average you pay.

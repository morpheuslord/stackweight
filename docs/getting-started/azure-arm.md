# Parse an Azure ARM template

Stackweight reads Azure Resource Manager (ARM) JSON templates and prices what they deploy. It
evaluates parameters, variables, functions, copy loops, conditions and nested templates itself:
nothing is deployed, no Azure account is asked and nothing is downloaded. Every Azure resource
type becomes the type the `azurerm` Terraform provider uses for it
(`Microsoft.Network/loadBalancers` becomes `azurerm_lb`), so a template is priced, sized and
drawn by the same catalog as a Terraform stack and gives the same figures.

If the template was written in Bicep, upload the Bicep files instead:
[Parse a Bicep file](bicep.md).

## Prepare the stack

Put the template and everything it needs in one directory:

```text
web-arm/
  azuredeploy.json               the template
  azuredeploy.parameters.json    its values, read by itself
  nested/network.json            templates it links to, if any
```

- Any file name works. A JSON file is read as a template when its `$schema` names a deployment
  template; other JSON files are ignored.
- A template that another one links to is read as part of that one. Every other template is a
  stack of its own, and all of them are added up. Leave out templates you do not deploy.
- Keep linked templates in the directory, under the path that the end of their address has. A
  link such as `[uri(parameters('_artifactsLocation'), 'nested/network.json')]` is then found.
- Do not add real secrets. Values of `securestring` and `secureObject` parameters are not needed
  for an estimate and are never kept or shown.

An exported template works too: **Export template** on a resource group in the Azure portal, or
`az group export --name my-group > azuredeploy.json`.

## Parse and estimate

This template makes a network and any number of machines, each with a public address and a data
disk. Save it as `web-arm/azuredeploy.json`:

```json
{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "parameters": {
    "location": { "type": "string", "defaultValue": "[resourceGroup().location]" },
    "machines": { "type": "int", "defaultValue": 1 },
    "size": { "type": "string", "defaultValue": "Standard_B2s" },
    "adminPassword": { "type": "securestring" }
  },
  "variables": {
    "network": "vnet-web",
    "subnetId": "[resourceId('Microsoft.Network/virtualNetworks/subnets', variables('network'), 'apps')]"
  },
  "resources": [
    {
      "type": "Microsoft.Network/virtualNetworks",
      "apiVersion": "2024-05-01",
      "name": "[variables('network')]",
      "location": "[parameters('location')]",
      "properties": {
        "addressSpace": { "addressPrefixes": ["10.0.0.0/16"] },
        "subnets": [{ "name": "apps", "properties": { "addressPrefix": "10.0.1.0/24" } }]
      }
    },
    {
      "type": "Microsoft.Network/publicIPAddresses",
      "apiVersion": "2024-05-01",
      "name": "[concat('pip-web-', copyIndex())]",
      "location": "[parameters('location')]",
      "copy": { "name": "addresses", "count": "[parameters('machines')]" },
      "sku": { "name": "Standard" },
      "properties": { "publicIPAllocationMethod": "Static" }
    },
    {
      "type": "Microsoft.Network/networkInterfaces",
      "apiVersion": "2024-05-01",
      "name": "[concat('nic-web-', copyIndex())]",
      "location": "[parameters('location')]",
      "copy": { "name": "interfaces", "count": "[parameters('machines')]" },
      "dependsOn": ["addresses", "[variables('network')]"],
      "properties": {
        "ipConfigurations": [
          {
            "name": "public",
            "properties": {
              "subnet": { "id": "[variables('subnetId')]" },
              "publicIPAddress": {
                "id": "[resourceId('Microsoft.Network/publicIPAddresses', concat('pip-web-', copyIndex()))]"
              }
            }
          }
        ]
      }
    },
    {
      "type": "Microsoft.Compute/virtualMachines",
      "apiVersion": "2024-07-01",
      "name": "[concat('vm-web-', copyIndex())]",
      "location": "[parameters('location')]",
      "copy": { "name": "machines", "count": "[parameters('machines')]" },
      "dependsOn": ["interfaces"],
      "properties": {
        "hardwareProfile": { "vmSize": "[parameters('size')]" },
        "osProfile": {
          "computerName": "[concat('web', copyIndex())]",
          "adminUsername": "azureuser",
          "adminPassword": "[parameters('adminPassword')]",
          "linuxConfiguration": { "disablePasswordAuthentication": false }
        },
        "storageProfile": {
          "imageReference": {
            "publisher": "Canonical",
            "offer": "ubuntu-24_04-lts",
            "sku": "server",
            "version": "latest"
          },
          "osDisk": {
            "createOption": "FromImage",
            "diskSizeGB": 64,
            "managedDisk": { "storageAccountType": "Premium_LRS" }
          },
          "dataDisks": [
            {
              "lun": 0,
              "createOption": "Empty",
              "diskSizeGB": 128,
              "managedDisk": { "storageAccountType": "Premium_LRS" }
            }
          ]
        },
        "networkProfile": {
          "networkInterfaces": [
            {
              "id": "[resourceId('Microsoft.Network/networkInterfaces', concat('nic-web-', copyIndex()))]"
            }
          ]
        }
      }
    }
  ]
}
```

and its values as `web-arm/azuredeploy.parameters.json`:

```json
{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
  "contentVersion": "1.0.0.0",
  "parameters": { "machines": { "value": 2 } }
}
```

The outputs below use the repository's price file with made-up prices for tests (every SKU
starts with `FIXTURE-`), so they can be repeated without a network. For a real estimate, fetch
Azure's prices as shown in [Use real prices](#use-real-prices).

```sh
stackweight prices import \
  packages/core/tests/fixtures/pricing/snapshots/azure_stacks.rows.jsonl \
  --out azure-fixture.jsonl.gz --source "fixture: made-up prices"
```

```text
wrote azure-fixture.jsonl.gz: 77 azure price rows
```

Now estimate the stack. `location` says where the resource group is, because a template does
not:

```sh
stackweight estimate web-arm --prices azure-fixture.jsonl.gz --var location=westeurope
```

```text
RESOURCE                                    COMPONENT       CATEGORY      QUANTITY  MONTHLY USD
arm.azurerm_linux_virtual_machine.vm-web-0  vm_hours        fixed         730 hour        36.44
arm.azurerm_linux_virtual_machine.vm-web-0  os_disk_months  hidden    1 disk-month        11.52
arm.azurerm_linux_virtual_machine.vm-web-1  vm_hours        fixed         730 hour        36.44
arm.azurerm_linux_virtual_machine.vm-web-1  os_disk_months  hidden    1 disk-month        11.52
arm.azurerm_managed_disk.vm-web-0/0         disk_months     fixed     1 disk-month        21.60
arm.azurerm_managed_disk.vm-web-1/0         disk_months     fixed     1 disk-month        21.60
arm.azurerm_public_ip.pip-web-0             address_hours   fixed         730 hour         3.65
arm.azurerm_public_ip.pip-web-1             address_hours   fixed         730 hour         3.65

Total: 146.42 USD per month
Range: 146.42 to 146.42 USD per month
Coverage: 100% of resources (6 priced, 0 with assumptions, 8 free, 0 not priced, 0 excluded)
Prices: azure azure-20261226T015621Z-cd315d13a138
```

`stackweight parse` writes the resources, links and unknowns as
[`ParsedStack`](../reference/parsed-stack.md) JSON, and also takes a zip:

```sh
cd web-arm && zip -r ../web-arm.zip . && cd ..
stackweight parse web-arm.zip --out parsed.json --var location=westeurope
```

```text
wrote parsed.json: 12 resources, 0 unknowns, 0 warnings
```

`stackweight access web-arm` shows who can reach what.

### In the web app and from your terminal

Drop the zip on the project's upload page. Add a parameter file with the values you deploy with,
because an upload has no command line. What is still open shows under the unknowns of the scan,
where you can fill it in, `location` included.

The [commands that work like git](agent.md) take the same options and send only the result:

```sh
stackweight scan --var-file prod.parameters.json --var location=westeurope
```

## Put a load on it

A [load definition](../definitions.md) says what the users do and which resources do the work. Save
this as `load.yaml`, next to the directory. `vm-web-*` in the
[address](#addresses) stands for every machine of the copy loop:

```yaml title="load.yaml"
version: 1
drivers:
  users: {kind: count, value: 10000}
  pages: {kind: rate, value: 50, per: users, every: day}
  peak_factor: {kind: count, value: 3}

actions:
  view_page:
    rate: "drivers.users * drivers.pages"
    request:
      at: "arm.azurerm_linux_virtual_machine.vm-web-*"
      reply: 80KB
      steps:
        - {do: compute, time: 30ms}
```

`stackweight evaluate` works out the traffic, prices what it causes and compares it with what each
resource can take:

```sh
stackweight evaluate web-arm --prices azure-fixture.jsonl.gz --var location=westeurope \
  --definitions load.yaml
```

```text
Scenario: baseline
Total: 146.42 USD per month
Range: 146.42 to 146.42 USD per month
Coverage: 95% of resources (6 priced, 0 with assumptions, 8 free, 0 not priced, 0 excluded)
Not in the total: 2 charges have no price, on resources that are priced otherwise
Not priced:
  arm.azurerm_linux_virtual_machine.vm-web-0 (azure.bandwidth_egress): price_not_found: Bandwidth ...
  arm.azurerm_linux_virtual_machine.vm-web-1 (azure.bandwidth_egress): price_not_found: Bandwidth ...

Bottlenecks (2 of 2, the first to be full on top):
RANK  RESOURCE                                    DIMENSION     PEAK USE  SATURATION SCALE
   1  arm.azurerm_linux_virtual_machine.vm-web-0  cpu_ms_per_s     65.1%             1.54x
   2  arm.azurerm_linux_virtual_machine.vm-web-1  cpu_ms_per_s     65.1%             1.54x
Saturation scale: the multiple of today's drivers at which peak use reaches 100%.

Unserved demand: none
Not assessable: 4 resource dimensions
  2  no benchmark for azurerm_linux_virtual_machine on api_request_per_s
  2  no benchmark for azurerm_linux_virtual_machine on network_bps

Prices: azure azure-20261226T015621Z-cd315d13a138
```

`stackweight load` adds the response times and plays a load over time. Here the traffic rises to 12
times the average within five minutes and stays there for three hours:

```sh
stackweight load web-arm --prices azure-fixture.jsonl.gz --var location=westeurope \
  --definitions load.yaml --profile spike:to=12,rise=5m,hold=3h
```

```text
...
Response time in ms, steady load:
ACTION     LOAD     PER S  IDLE  MEAN   P50   P95  P99
view_page  average  5.787  30.0  30.1  20.1  92.5  142
view_page  peak     17.36  30.0  30.5  20.4  93.6  144

Limits (1 of 1, the first to be full on top):
RESOURCE                                                  LIMIT  AVERAGE   PEAK  HOLDS UNTIL
arm.azurerm_linux_virtual_machine.vm-web-0 and 1 like it  CPU      21.7%  65.1%        4.61x
Holds until: the multiple of the average load at which it is full, with every
instance its scaling may add.

Profile: spike, 5.2 h in steps of 13 s, peak 12x the average at 00:35
Requests: 814,240, 0 failed (0.0%)
Breaks first: nothing breaks

...
Cost of this time: 1.04 USD, the same cost as at the usual load
Without a profile: 146.42 USD per month
...
```

The two machines are alike and share the pages, so they are looked at as one group. A `Standard_B2s` is a
burstable size: both tables compare the load with the fifth of its two vCPUs that it may use all day. A
machine saves up credits while it does less, and they carry it through these three hours above that.
[Evaluate load and bottlenecks](load.md#load-over-time) explains the rest of the output and the other
profiles.

The replies of 80 KB go out to the internet, which Azure charges for. The made-up price file has no
price for that, so it is not in the total and stands under `Not priced:`. A warning says which service to
add to the price file. With real prices it is in the total, when you fetch the service `Bandwidth`.

A larger example is in the repository: a web tier in a scale set, a load balancer, PostgreSQL and
storage, with a definition whose targets are types in place of addresses. The same file fits the
ARM, [Bicep](bicep.md) and Terraform versions of the stack:

```sh
stackweight evaluate packages/core/tests/fixtures/stacks/arm/azure_web \
  --prices azure-fixture.jsonl.gz --definitions packages/core/tests/fixtures/definitions/azure_web.yaml
```

## Give parameters their values

From the weakest to the strongest:

1. `defaultValue` in the template.
2. `<template>.parameters.json` next to the template: `azuredeploy.parameters.json` for
   `azuredeploy.json`. It is read by itself.
3. `--var-file FILE`, any number of times. Use it for a file per environment, such as
   `--var-file azuredeploy.parameters.prod.json`. A path that exists from the current directory
   is used as given; otherwise it is looked up next to the template and must stay inside the stack.
4. `--var NAME=VALUE`. A value that starts with `[` or `{` is read as JSON.

For example, one machine instead of two:

```sh
stackweight estimate web-arm --prices azure-fixture.jsonl.gz \
  --var location=westeurope --var machines=1
```

```text
RESOURCE                                    COMPONENT       CATEGORY      QUANTITY  MONTHLY USD
arm.azurerm_linux_virtual_machine.vm-web-0  vm_hours        fixed         730 hour        36.44
arm.azurerm_linux_virtual_machine.vm-web-0  os_disk_months  hidden    1 disk-month        11.52
arm.azurerm_managed_disk.vm-web-0/0         disk_months     fixed     1 disk-month        21.60
arm.azurerm_public_ip.pip-web-0             address_hours   fixed         730 hour         3.65

Total: 73.21 USD per month
Range: 73.21 to 73.21 USD per month
Coverage: 100% of resources (3 priced, 0 with assumptions, 5 free, 0 not priced, 0 excluded)
Prices: azure azure-20261226T015621Z-cd315d13a138
```

`location` also sets where the resource group is, for `resourceGroup().location`. Write the
region's name (`westeurope`) or its display name (`West Europe`). When it is not given and the
rest of the template names a region, that region is used and marked as assumed; otherwise the
region stays unknown and nothing in it is priced.

To see what other values change, parse the template once with each and compare the results:

```sh
stackweight parse web-arm --out two.json --var location=westeurope
stackweight parse web-arm --out three.json --var location=westeurope --var machines=3
stackweight compare two.json three.json --prices azure-fixture.jsonl.gz --load load.yaml
```

```text
$73 a month more ($146 to $220, 50%)
The largest rise is vm-web-2 (+$48). The system now holds up to 23,040 users, up from 15,360.

A MONTH  WHAT              WHY                                WHERE
 +47.96  vm-web-2 added    Standard_B2s server in westeurope  azuredeploy.json:55
 +21.60  vm-web-2/0 added  Managed disk in westeurope         azuredeploy.json:55
  +3.65  pip-web-2 added   Standard public ip in westeurope   azuredeploy.json:25
 +73.21  together

Load, baseline:
  Holds 23,040 users, 15,360 before.
  Would break first: vm-web-0 and 2 like it, CPU, 43% full with 10,000 users at the peak.
  ...

STATUS  RESOURCE                                                     BEFORE  AFTER
added   arm.azurerm_linux_virtual_machine.vm-web-2                        -    $48
added   arm.azurerm_managed_disk.vm-web-2/0                               -    $22
added   arm.azurerm_public_ip.pip-web-2                                   -  $3.65
added   arm.azurerm_network_interface.nic-web-2                           -     $0
added   arm.azurerm_virtual_machine_data_disk_attachment.vm-web-2/0       -     $0

With a part that has no price: vm-web-0, vm-web-1, vm-web-2
```

[Compare two versions](compare.md) explains the output and compares two versions of the files.

A value that `allowedValues` does not list is not used, and the reason says so. A parameter that
a parameter file takes from Key Vault stays a secret.

## What is read

| Part of a template | How it is read |
| --- | --- |
| Expressions | Every function of the [ARM function reference](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/template-functions) that does not ask Azure: strings, arrays, objects, numbers, dates, comparison, lambdas, CIDR, scopes and resource ids. User functions too |
| `copy` | On resources, properties, variables and outputs, with `copyIndex()` by name and offset |
| `condition` | False leaves a resource out. When the answer is not known, the resource is kept and marked conditional |
| Child resources | Nested in `resources`, written as `parent/child`, or listed in the parent's properties (subnets, load balancer pools, data disks, AKS node pools) |
| Nested and linked templates | Inner and outer expression scope, parameters and outputs between them, other resource groups, subscriptions, management groups and the tenant |
| `languageVersion` 2.0 | Symbolic names, `existing` resources, `definitions` and nullable parameters |
| `dependsOn` | Read, and not drawn: it says what is deployed first, not what uses what |

Links come from the values: a resource id from `resourceId()`, `reference()` or an output
connects two resources. So does a host name or connection string in an application's settings
that names a server of the stack (`sql-shop.database.windows.net`).

### Addresses

An address is `arm.`, the type and the name: `arm.azurerm_linux_virtual_machine.vm-web-0`. In a
nested template, `module.<deployment name>.` comes in between; a resource inside another one has
both names (`arm.azurerm_subnet.vnet-web/apps`), and a copy whose count is not known ends in
`[*]`. With several templates in one stack the file's path is added:
`arm.network/azuredeploy.json:azurerm_virtual_network.hub`. Use addresses in usage files and
load definitions; a name with a generated part shows it in braces (`st{uniqueString}`).

### Resource types

About 300 Azure resource types are mapped, with their nested parts: compute, disks, scale sets,
AKS, container apps, networking, load balancers, application gateways, firewalls, VPN, Front
Door, App Service and Functions, SQL, PostgreSQL, MySQL, Cosmos DB, Redis, storage, Service Bus,
Event Hubs, Event Grid, monitoring, Key Vault, Data Factory, Synapse, Databricks, Data Explorer
and AI services. The files are in
`packages/core/src/stackweight/catalog/data/arm`, one entry per type with a link to its page.
The [coverage page](../catalog/coverage.md) lists which types have a price. A mapped type without
one is shown as not priced, never as $0.

## What stays unknown, and why

| Reason | What to do |
| --- | --- |
| `parameter has no value: NAME` | Add it to a parameter file or pass `--var NAME=VALUE` |
| `the resource group's location is not in the template: set location` | Pass `--var location=REGION` |
| `known after apply: ADDRESS` | Nothing. Azure decides the value when it deploys the resource, such as a host name or a key; the link to the resource is kept |
| `known only once TYPE NAME is deployed` | Nothing. The value belongs to a resource outside the stack |
| `FUNCTION asks Azure what the region offers` | Nothing. `pickZones()` and the zone functions depend on the subscription |

`uniqueString()` and `guid()` give a value only Azure can work out. It is the same wherever the
arguments are the same, so names still match, and it is shown as `{uniqueString}`.

## Warnings

A problem in one file never stops the scan. The rest is still read. `estimate`,
`evaluate`, `load`, `compare` and `access` print the warnings about what is left out on standard error,
five at most. `stackweight parse` counts them and writes all of them to its file:

```sh
jq -r '.warnings[] | "\(.code): \(.message)"' parsed.json
```

In the web app they are on the scan's Unknowns list.

| Code | Meaning |
| --- | --- |
| `json_syntax` | A file is not valid JSON. The message has the file and line |
| `azure_linked_template` | A linked template is not in the stack, so its resources are missing from the estimate. Add the file |
| `azure_parameters` | A parameter file or one of its values could not be used |
| `azure_assumed` | A fact had to be assumed, such as Linux for a machine whose image is not known |
| `azure_module_not_read` | A nested template could not be read, or is past the limits |
| `azure_template_not_read` | The template itself could not be read |
| `azure_template_limit` | The template is larger than the limits below |
| `unknown_parameter` | `--var` names a parameter that no template has |
| `unsupported_resource_type` | Resource types this version does not know, with how many there are |

Limits per template: 5 MB per file, 50,000 resources, 5,000 nested deployments, 10,000 copies in
one loop (Azure itself stops at 800).

## Use real prices

```sh
stackweight prices fetch azure --region westeurope \
  --service "Virtual Machines" --service Storage --service "Virtual Network" \
  --service Bandwidth --out azure.jsonl.gz
stackweight estimate web-arm --prices azure.jsonl.gz --var location=westeurope
```

`fetch` reads the public Azure Retail Prices API and needs no account. Name every service the
stack uses, as Azure names it; leave out `--region` when the stack spans several regions. The
server fetches prices by itself ([Estimate monthly cost](estimate.md)).

## From Python

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

options = ParseOptions(var_overrides={"location": "westeurope"})
stack = parse_stack(Path("web-arm"), options)
for resource in stack.resources:
    print(resource.address, resource.placement.region.value)
```

To read one template instead of a directory, use `ArmParser` from the
[Python API](../reference/python-api.md#parsing-azure-templates).

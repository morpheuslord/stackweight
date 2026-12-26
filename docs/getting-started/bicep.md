# Parse a Bicep file

Stackweight reads Bicep files as they are. You do not need the Bicep CLI, and nothing is
compiled, deployed or downloaded: the parser evaluates parameters, variables, functions, loops,
conditions and modules itself. The result is the same as for the
[ARM template](azure-arm.md) that Bicep would write, and the same as for a Terraform stack with
the same resources.

## Prepare the stack

Put the main file, its modules and its parameter file in one directory:

```text
web-bicep/
  main.bicep               the file you deploy
  main.bicepparam          its values, read by itself
  main.prod.bicepparam     values of one environment, read when you name it
  modules/machine.bicep    modules it uses
```

- A file that another one uses as a module or imports is read as part of that one. Every other
  file with resources or modules is a stack of its own, and all of them are added up. Leave out
  files you do not deploy.
- Include the files that `loadTextContent()`, `loadJsonContent()` and `loadYamlContent()` read
  when they decide what is deployed.
- **Modules from a registry** (`br:`, `br/public:`) and template specs (`ts:`) are not in your
  files, and they are not downloaded. Run `bicep build main.bicep` and put `main.json` next to
  `main.bicep`: Stackweight then reads that file in place of the Bicep one, modules included, and
  says so.
- If the compiled `main.json` or `azuredeploy.json` is there and every module is too, only the
  Bicep file is read, so nothing is counted twice. The scan says so.

## Parse and estimate

This is the stack of the [ARM guide](azure-arm.md) again: a network and any number of machines,
each with a public address and a data disk. Save it as `web-bicep/main.bicep`:

```bicep
param location string = resourceGroup().location
param machines int = 1
param size string = 'Standard_B2s'

@secure()
param adminPassword string

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-web'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [{ name: 'apps', properties: { addressPrefix: '10.0.1.0/24' } }]
  }
}

module web 'modules/machine.bicep' = [for i in range(0, machines): {
  name: 'web-${i}'
  params: {
    name: 'web-${i}'
    location: location
    size: size
    subnetId: vnet.properties.subnets[0].id
    adminPassword: adminPassword
  }
}]
```

its module as `web-bicep/modules/machine.bicep`:

```bicep
param name string
param location string
param size string
param subnetId string

@secure()
param adminPassword string

resource address 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-${name}'
  location: location
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: 'nic-${name}'
  location: location
  properties: {
    ipConfigurations: [
      {
        name: 'public'
        properties: { subnet: { id: subnetId }, publicIPAddress: { id: address.id } }
      }
    ]
  }
}

resource machine 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: 'vm-${name}'
  location: location
  properties: {
    hardwareProfile: { vmSize: size }
    osProfile: {
      computerName: name
      adminUsername: 'azureuser'
      adminPassword: adminPassword
      linuxConfiguration: { disablePasswordAuthentication: false }
    }
    storageProfile: {
      imageReference: {
        publisher: 'Canonical'
        offer: 'ubuntu-24_04-lts'
        sku: 'server'
        version: 'latest'
      }
      osDisk: {
        createOption: 'FromImage'
        diskSizeGB: 64
        managedDisk: { storageAccountType: 'Premium_LRS' }
      }
      dataDisks: [
        {
          lun: 0
          createOption: 'Empty'
          diskSizeGB: 128
          managedDisk: { storageAccountType: 'Premium_LRS' }
        }
      ]
    }
    networkProfile: { networkInterfaces: [{ id: nic.id }] }
  }
}
```

and its values as `web-bicep/main.bicepparam`:

```bicep
using 'main.bicep'

param machines = 2
param adminPassword = readEnvironmentVariable('ADMIN_PASSWORD', '')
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

Now estimate the stack. `location` says where the resource group is, because a Bicep file does
not:

```sh
stackweight estimate web-bicep --prices azure-fixture.jsonl.gz --var location=westeurope
```

```text
RESOURCE                                                   COMPONENT       CATEGORY      QUANTITY  MONTHLY USD
bicep.module.web[0].azurerm_linux_virtual_machine.machine  vm_hours        fixed         730 hour        36.44
bicep.module.web[0].azurerm_linux_virtual_machine.machine  os_disk_months  hidden    1 disk-month        11.52
bicep.module.web[0].azurerm_managed_disk.machine/0         disk_months     fixed     1 disk-month        21.60
bicep.module.web[0].azurerm_public_ip.address              address_hours   fixed         730 hour         3.65
bicep.module.web[1].azurerm_linux_virtual_machine.machine  vm_hours        fixed         730 hour        36.44
bicep.module.web[1].azurerm_linux_virtual_machine.machine  os_disk_months  hidden    1 disk-month        11.52
bicep.module.web[1].azurerm_managed_disk.machine/0         disk_months     fixed     1 disk-month        21.60
bicep.module.web[1].azurerm_public_ip.address              address_hours   fixed         730 hour         3.65

Total: 146.42 USD per month
Range: 146.42 to 146.42 USD per month
Coverage: 100% of resources (6 priced, 0 with assumptions, 8 free, 0 not priced, 0 excluded)
Prices: azure azure-20261226T015621Z-cd315d13a138
```

`stackweight parse` writes the resources, links and unknowns as
[`ParsedStack`](../reference/parsed-stack.md) JSON, and also takes a zip:

```sh
stackweight parse web-bicep --out parsed.json --var location=westeurope
```

```text
wrote parsed.json: 12 resources, 0 unknowns, 0 warnings
```

`stackweight access web-bicep` shows who can reach what.

### In the web app and from your terminal

Zip the directory and drop it on the project's upload page. Include the `.bicepparam` file with
the values you deploy with, named after the main file, because an upload has no command line.
What is still open shows under the unknowns of the scan, where you can fill it in, `location`
included.

The [commands that work like git](agent.md) take the same options and send only the result:

```sh
stackweight scan --var-file main.prod.bicepparam --var location=westeurope
```

## Put a load on it

A [load definition](../definitions.md) says what the users do and which resources do the work. Save
this as `load.yaml`, next to the directory. `web[*]` in the
[address](#addresses) stands for every module of the loop:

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
      at: "bicep.module.web[*].azurerm_linux_virtual_machine.machine"
      reply: 80KB
      steps:
        - {do: compute, time: 30ms}
```

`stackweight evaluate` works out the traffic, prices what it causes and compares it with what each
resource can take:

```sh
stackweight evaluate web-bicep --prices azure-fixture.jsonl.gz --var location=westeurope \
  --definitions load.yaml
```

```text
Scenario: baseline
Total: 146.42 USD per month
Range: 146.42 to 146.42 USD per month
Coverage: 95% of resources (6 priced, 0 with assumptions, 8 free, 0 not priced, 0 excluded)
Not in the total: 2 charges have no price, on resources that are priced otherwise
Not priced:
  bicep.module.web[0].azurerm_linux_virtual_machine.machine (azure.bandwidth_egress): price_not_found: Bandwidth ...
  bicep.module.web[1].azurerm_linux_virtual_machine.machine (azure.bandwidth_egress): price_not_found: Bandwidth ...

Bottlenecks (2 of 2, the first to be full on top):
RANK  RESOURCE                                                   DIMENSION     PEAK USE  SATURATION SCALE
   1  bicep.module.web[0].azurerm_linux_virtual_machine.machine  cpu_ms_per_s     65.1%             1.54x
   2  bicep.module.web[1].azurerm_linux_virtual_machine.machine  cpu_ms_per_s     65.1%             1.54x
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
stackweight load web-bicep --prices azure-fixture.jsonl.gz --var location=westeurope \
  --definitions load.yaml --profile spike:to=12,rise=5m,hold=3h
```

```text
...
Response time in ms, steady load:
ACTION     LOAD     PER S  IDLE  MEAN   P50   P95  P99
view_page  average  5.787  30.0  30.1  20.1  92.5  142
view_page  peak     17.36  30.0  30.5  20.4  93.6  144

Limits (1 of 1, the first to be full on top):
RESOURCE                                                                 LIMIT  AVERAGE   PEAK  HOLDS UNTIL
bicep.module.web[0].azurerm_linux_virtual_machine.machine and 1 like it  CPU      21.7%  65.1%        4.61x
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
[ARM](azure-arm.md), Bicep and Terraform versions of the stack:

```sh
stackweight evaluate packages/core/tests/fixtures/stacks/bicep/azure_web \
  --prices azure-fixture.jsonl.gz --definitions packages/core/tests/fixtures/definitions/azure_web.yaml
```

## Give parameters their values

From the weakest to the strongest:

1. The default in the Bicep file.
2. `main.bicepparam` and `main.parameters.json` next to `main.bicep`. They are read by themselves.
3. `--var-file FILE`, any number of times, with a `.bicepparam` or a parameter `.json` file. A
   path that exists from the current directory is used as given; otherwise it is looked up next
   to the template and must stay inside the stack.
4. `--var NAME=VALUE`. A value that starts with `[` or `{` is read as JSON.

For another environment, write `web-bicep/main.prod.bicepparam`:

```bicep
using 'main.bicep'

param machines = 3
param size = 'Standard_D2s_v5'
```

and name it:

```sh
stackweight estimate web-bicep --prices azure-fixture.jsonl.gz \
  --var-file main.prod.bicepparam --var location=westeurope
```

```text
RESOURCE                                                   COMPONENT       CATEGORY      QUANTITY  MONTHLY USD
bicep.module.web[0].azurerm_linux_virtual_machine.machine  vm_hours        fixed         730 hour        84.10
bicep.module.web[0].azurerm_linux_virtual_machine.machine  os_disk_months  hidden    1 disk-month        11.52
bicep.module.web[0].azurerm_managed_disk.machine/0         disk_months     fixed     1 disk-month        21.60
bicep.module.web[0].azurerm_public_ip.address              address_hours   fixed         730 hour         3.65
bicep.module.web[1].azurerm_linux_virtual_machine.machine  vm_hours        fixed         730 hour        84.10
bicep.module.web[1].azurerm_linux_virtual_machine.machine  os_disk_months  hidden    1 disk-month        11.52
bicep.module.web[1].azurerm_managed_disk.machine/0         disk_months     fixed     1 disk-month        21.60
bicep.module.web[1].azurerm_public_ip.address              address_hours   fixed         730 hour         3.65
bicep.module.web[2].azurerm_linux_virtual_machine.machine  vm_hours        fixed         730 hour        84.10
bicep.module.web[2].azurerm_linux_virtual_machine.machine  os_disk_months  hidden    1 disk-month        11.52
bicep.module.web[2].azurerm_managed_disk.machine/0         disk_months     fixed     1 disk-month        21.60
bicep.module.web[2].azurerm_public_ip.address              address_hours   fixed         730 hour         3.65

Total: 362.60 USD per month
Range: 362.60 to 362.60 USD per month
Coverage: 100% of resources (9 priced, 0 with assumptions, 11 free, 0 not priced, 0 excluded)
Prices: azure azure-20261226T015621Z-cd315d13a138
```

To see what changes from one environment to the other, parse the files once with each and compare
the results:

```sh
stackweight parse web-bicep --out test.json --var location=westeurope
stackweight parse web-bicep --out prod.json --var location=westeurope \
  --var-file main.prod.bicepparam
stackweight compare test.json prod.json --prices azure-fixture.jsonl.gz --load load.yaml
```

```text
$216 a month more ($146 to $363, 148%)
The largest rise is machine (bicep.module.web[2].azurerm_linux_virtual_machine.machine) (+$96). The system now holds up to 115,200 users, up from 15,360.

A MONTH  WHAT                                                                               WHY                                    WHERE
 +95.62  machine (bicep.module.web[2].azurerm_linux_virtual_machine.machine) added          Standard_D2s_v5 server in westeurope   modules/machine.bicep:29
 +47.65  machine (bicep.module.web[0].azurerm_linux_virtual_machine.machine) made bigger    size: Standard_B2s to Standard_D2s_v5  modules/machine.bicep:29
 +47.65  machine (bicep.module.web[1].azurerm_linux_virtual_machine.machine) made bigger    size: Standard_B2s to Standard_D2s_v5  modules/machine.bicep:29
 +21.60  machine/0 managed disk (bicep.module.web[2].azurerm_managed_disk.machine/0) added  Managed disk in westeurope             modules/machine.bicep:29
  +3.65  address (bicep.module.web[2].azurerm_public_ip.address) added                      Standard public ip in westeurope       modules/machine.bicep:9
+216.17  together

...
```

[Compare two versions](compare.md) explains the output and compares two versions of the files.

A `.bicepparam` file may use variables, functions, `import` and `extends`. `using` decides which
file it belongs to: with several main files in one stack, it is left out for the others.
`readEnvironmentVariable('NAME', 'default')` gives the default; environment variables of the
machine that runs Stackweight are never read. `getSecret()` stays a secret.

`location` also sets where the resource group is, for `resourceGroup().location`. When it is not
given and the rest of the file names a region, that region is used and marked as assumed;
otherwise the region stays unknown and nothing in it is priced.

## What is read

| Part of the language | How it is read |
| --- | --- |
| Types and parameters | All types, user-defined types, unions, nullable values, decorators. `@allowed` is checked; `@secure()` values are never kept or shown |
| Expressions | All operators, string interpolation, multi-line strings, `.?`, `[?]` and `??`, spread, lambdas, and every function that does not ask Azure |
| `func`, `import`, `import *` | User functions, and variables, types and functions exported by other files |
| Loops and conditions | `for` on resources, modules, properties, variables and outputs, with an index and `if` |
| Resources | Nested children, `parent`, `scope`, `existing`, the `::` accessor |
| `module` | Local Bicep files and ARM JSON templates, at every scope, with outputs passed between them |
| Files | `loadTextContent()`, `loadFileAsBase64()`, `loadJsonContent()`, `loadYamlContent()` and `loadDirectoryFileInfo()`, inside the stack only |
| Target scopes | Resource group, subscription, management group and tenant |

A resource declared as `existing` is drawn and linked, and carries no cost, unless the same stack
deploys it.

### Addresses

An address is `bicep.`, the type and the symbolic name:
`bicep.azurerm_virtual_network.vnet`. A loop adds its index
(`bicep.azurerm_public_ip.address[1]`), a module comes first
(`bicep.module.web[0].azurerm_public_ip.address`) and a resource inside another one has both
names (`bicep.azurerm_subnet.vnet/apps`). A loop whose length is not known ends in `[*]`. With
several main files in one stack the file's path is added:
`bicep.envs/prod/main.bicep:azurerm_virtual_network.vnet`. Use addresses in usage files and load
definitions.

The mapped resource types are the ones of ARM templates; see
[Resource types](azure-arm.md#resource-types).

## What stays unknown, and why

| Reason | What to do |
| --- | --- |
| `parameter has no value: NAME` | Add it to a `.bicepparam` file or pass `--var NAME=VALUE` |
| `the resource group's location is not in the template: set location` | Pass `--var location=REGION` |
| `known after apply: ADDRESS` | Nothing. Azure decides the value when it deploys the resource, such as `properties.fullyQualifiedDomainName` or `listKeys()`; the link to the resource is kept |
| `known only once TYPE NAME is deployed` | Nothing. The value belongs to an `existing` resource outside the stack |
| `it is read from the environment variable NAME` | Give `readEnvironmentVariable()` a default, or pass `--var` |

`uniqueString()` and `guid()` give a value only Azure can work out. It is the same wherever the
arguments are the same, so names still match, and it is shown as `{uniqueString}`.

## Warnings

A problem in one place never stops the scan. The rest is still read. `estimate`,
`evaluate`, `load`, `compare` and `access` print the warnings about what is left out on standard error,
five at most. `stackweight parse` counts them and writes all of them to its file:

```sh
jq -r '.warnings[] | "\(.code): \(.message)"' parsed.json
```

In the web app they are on the scan's Unknowns list.

| Code | Meaning |
| --- | --- |
| `bicep_syntax` | One statement could not be read. The message has the file and line, and the next statement is read again |
| `azure_module_not_in_stack` | A module comes from a registry or a template spec, so its resources are missing from the estimate. Add the output of `bicep build` |
| `azure_compiled_used` | The compiled JSON was read because such a module is missing. Build it again when the Bicep file is newer |
| `azure_compiled_skipped` | The compiled JSON was left out because the Bicep file was read |
| `azure_module_not_read` | A module's file is missing, uses itself, or is past the limits |
| `azure_template_not_read` | The file itself could not be read |
| `azure_parameters` | A parameter file or one of its values could not be used |
| `azure_assumed` | A fact had to be assumed, such as Linux for a machine whose image is not known |
| `unknown_parameter` | `--var` names a parameter that no file has |
| `unsupported_resource_type` | Resource types this version does not know, with how many there are |

## Use real prices

```sh
stackweight prices fetch azure --region westeurope \
  --service "Virtual Machines" --service Storage --service "Virtual Network" \
  --service Bandwidth --out azure.jsonl.gz
stackweight estimate web-bicep --prices azure.jsonl.gz --var location=westeurope
```

`fetch` reads the public Azure Retail Prices API and needs no account. Name every service the
stack uses, as Azure names it; leave out `--region` when the stack spans several regions. The
server fetches prices by itself ([Estimate monthly cost](estimate.md)).

## From Python

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

options = ParseOptions(
    var_files=[Path("main.prod.bicepparam")], var_overrides={"location": "westeurope"}
)
stack = parse_stack(Path("web-bicep"), options)
for resource in stack.resources:
    print(resource.address, resource.placement.region.value)
```

To read one file instead of a directory, use `BicepParser` from the
[Python API](../reference/python-api.md#parsing-azure-templates).

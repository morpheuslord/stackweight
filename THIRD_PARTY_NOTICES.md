# Third-party notices

Stackweight is licensed under the Apache License 2.0 (see `LICENSE`).

## Infracost

Some catalog cost model files under `packages/core/src/stackweight/catalog/data/` were written
using the cost models in Infracost (<https://github.com/infracost/infracost>) as a reference.
Each such file says so in a header comment and sets `derived_from_infracost: true`.

Infracost is licensed under the Apache License 2.0:

```text
Copyright 2021 Infracost Inc.

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    https://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

## AWS Serverless Application Model

`packages/core/src/stackweight/parsers/cloudformation/sam_policies.yaml` holds the policy
templates of the AWS Serverless Application Model
(<https://github.com/aws/serverless-application-model>, `policy_templates.json`), shortened to
their statements. It is licensed under the Apache License 2.0, whose text is above. Copyright
Amazon.com, Inc. or its affiliates.

## Microsoft's public names for Azure

Two files hold lists of names taken from Microsoft's public sources, with no other content:

- `packages/core/src/stackweight/parsers/azure/roles.py`: the names and ids of Azure's built-in
  roles, from the Azure documentation (<https://github.com/MicrosoftDocs/azure-docs>, CC-BY-4.0).
- `packages/core/tests/parsers/azure/schema_names.jsonl`: resource type and property names, used
  by the tests only, from <https://github.com/Azure/bicep-types-az> (MIT, Copyright (c)
  Microsoft Corporation).

## Dependencies under copyleft licences

Stackweight's own code is Apache-2.0. Most runtime dependencies use permissive licences (MIT,
BSD, ISC, Apache-2.0, PSF). The components below use weak copyleft licences. None of them is
modified or copied into this repository: each is installed from its official package as a
separate library, loaded at run time through its public interface, and can be replaced by a
user-built copy of the same version (or a compatible one) without changing Stackweight. Their
source is available from the projects linked.

| Component | Licence | Where | How it is used |
| --- | --- | --- | --- |
| [dramatiq](https://github.com/Bogdanp/dramatiq) | LGPL-3.0-or-later | server | Background job queue. Imported as a Python package (`import dramatiq`). |
| [psycopg](https://github.com/psycopg/psycopg) and `psycopg-binary` | LGPL-3.0-only | server | PostgreSQL driver for price snapshot loading. Imported as a Python package. The binary wheel bundles the PostgreSQL client library (libpq) and the libraries it needs, each under its own licence. |
| [certifi](https://github.com/certifi/python-certifi) | MPL-2.0 | core, server | CA certificate bundle used by httpx. Read unmodified. |
| [libvips](https://github.com/libvips/libvips) (`@img/sharp-libvips-*`) | LGPL-3.0-or-later | web | Prebuilt shared library that Next.js's image optimiser loads through `sharp`. Dynamically linked. |
| [elkjs](https://github.com/kieler/elkjs) | EPL-2.0 or GPL-3.0-or-later | web | Graph layout library, used under EPL-2.0. Imported unmodified. |
| [DOMPurify](https://github.com/cure53/DOMPurify) | MPL-2.0 or Apache-2.0 | web | HTML sanitiser that the Monaco script editor uses for hover text. Used under Apache-2.0. Imported unmodified. |
| [GSAP](https://gsap.com) | GSAP Standard "no charge" licence | web | Animation library for interface motion (dialogs, menus, meters, the sign-in drawing). Free to use; imported unmodified. |

The web app also bundles two fonts under the SIL Open Font License 1.1 (Instrument Sans and
IBM Plex Mono, from `@fontsource`), and its build reads browser support data from
`caniuse-lite` (CC-BY-4.0).

CI checks the licences of every runtime dependency on each push (`tools/ci/check_licenses.py`
for Python and `tools/ci/check-web-licenses.mjs` for the web app). A new dependency under a
licence that is not on their allow lists fails the check until it is reviewed and added here.

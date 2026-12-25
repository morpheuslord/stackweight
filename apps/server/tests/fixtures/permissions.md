# 3.4 Permissions

A copy of the permission table in the design (section 3.4). The RBAC test checks the code
against it row by row; change both together.

| Permission | owner | admin | member | maintainer | editor | viewer |
|---|---|---|---|---|---|---|
| `org.delete` | yes | | | | | |
| `org.owners.manage` | yes | | | | | |
| `org.settings.update` | yes | yes | | | | |
| `org.members.manage` | yes | yes | | | | |
| `org.teams.manage` | yes | yes | | | | |
| `org.audit.read` | yes | yes | | | | |
| `org.read` | yes | yes | yes | | | |
| `project.create` | yes | yes | setting | | | |
| `project.delete` | yes | yes | | yes | | |
| `project.settings.update` | yes | yes | | yes | | |
| `project.access.manage` | yes | yes | | yes | | |
| `project.read` | yes | yes | | yes | yes | yes |
| `agentkey.manage` | yes | yes | | yes | | |
| `scan.create` | yes | yes | | yes | yes | |
| `scan.delete` | yes | yes | | yes | | |
| `scan.read` | yes | yes | | yes | yes | yes |
| `scan.update` | yes | yes | | yes | yes | |
| `scenario.write` | yes | yes | | yes | yes | |
| `definitions.write` | yes | yes | | yes | yes | |
| `benchmarks.import` | yes | yes | | yes | yes | |
| `history.write` | yes | yes | | yes | yes | |

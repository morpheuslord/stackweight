# Access control

Stackweight's server groups people into organisations. An organisation holds teams and
projects; a project holds scans, scenarios, definition sets, benchmark entries and agent
keys. What someone can do follows from their organisation role and the project grants that
reach them.

## Give somebody access

1. **Bring them into the organisation.** An owner or admin opens **Invitations**, enters the address and
   picks a role, `member` for most people. The invitation goes out by [mail](deploy/email.md), or shows
   a link to pass on when the server sends none. It is good for seven days, and only for that address.
2. **Put people who work together into a team** under **Teams**. This is optional, but one grant for a
   team is easier to keep right than ten for its members.
3. **Give them a project.** A maintainer opens the project's **Access** page and adds the person or the
   team as `viewer`, `editor` or `maintainer`.

To take access away, remove the grant, or remove the person under **Members**, which ends all their team
memberships and grants at once. A superadmin can disable the account for the whole server under **Instance
administration**, **Users**; it also ends their sessions.

With [single sign-on](deploy/homelab.md#single-sign-on), an organisation can let people join by
signing in. They are members then, and see a project only once somebody grants it.

A machine gets a key instead: see [the agent](getting-started/agent.md).

## Roles

Organisation roles, one per member:

| Role | What it allows |
| --- | --- |
| `owner` | Everything in the organisation, including deleting it and managing owners. An organisation always keeps at least one owner. |
| `admin` | Members, teams, invitations, project creation and all project access. Cannot delete the organisation or change owners. |
| `member` | Sees the organisation and the projects they have a grant on. Creates projects only when the organisation setting "members can create projects" is on (off by default). |

Project roles, granted to a user or to a team:

| Role | What it allows |
| --- | --- |
| `maintainer` | Everything in the project: settings, how deployments fit together, the live mark, renaming a protected branch, access grants, agent keys, whether pushes may carry code, definitions, benchmarks and deleting scans. |
| `editor` | Uploads scans, starts, merges and tags branches, brings earlier versions back, creates and edits scenarios, edits definitions and imports benchmark results. |
| `viewer` | Reads everything in the project. Can try changes in the workspace without saving them. |

Organisation owners and admins hold `maintainer` on every project in their organisation.
A user's permissions on a project are the union of their organisation role's permissions
and every grant that reaches them, directly or through any of their teams. Grants count only
while the user is a member of the organisation.

## Permissions

The server checks permissions, never role names. This table is the one the server's tests
check the code against, row by row.

| Permission | owner | admin | member | maintainer | editor | viewer |
| --- | --- | --- | --- | --- | --- | --- |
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

`setting` means the permission depends on the organisation's "members can create projects"
setting.

Superadmins hold only instance permissions: `instance.pricing.refresh`,
`instance.settings.update`, `instance.orgs.create` and `instance.users.manage`. A superadmin
who should work inside an organisation is added to it like anyone else. Create the first
superadmin with `stackweight-server create-superadmin`.

A project's agent keys work on exactly one project and hold what their scopes give there:

| Scope | Permissions |
| --- | --- |
| `scan.submit` (the default) | `scan.submit` |
| `results.read` | `project.read`, `scan.read` (what a viewer reads) |
| `scans.manage` | `scan.update`, `scan.delete` (rename and delete the project's scans) |
| `history.write` | `history.write` (start, merge, rename and close branches, tag scans, bring earlier ones back) |
| `security.scan` | `security.scan` (take scans of the running cloud, get their sign-in to it, and send what they read; for the [scanner](deploy/security-scan.md)) |

A key gets its scopes when it is created; keys made before scopes existed hold
`scan.submit` only. A key that calls an endpoint of its own project that its scopes do not
allow gets 403 with the code `agent_key_scope_missing`; any other project or organisation
answers 404. See the [agent guide](getting-started/agent.md).

There is one more scope, `project.settings`, with the permission `project.settings.update`. A
project's key cannot have it, only a person's.

A personal key belongs to a person, who gets it by
[signing in with a code](reference/api.md#signing-in-with-a-code). It has the scopes `scan.submit`,
`results.read` and `history.write`, and on each project it does only what both the scopes and the
person's role allow. So a viewer's key cannot push, and a maintainer's key cannot delete a scan. It
changes settings and moves the live mark only with the scope `project.settings`, which the person
allows at a sign-in started with `stackweight login --allow-changes`. What the person loses, the key loses at once: a grant, their
membership, or access while an organisation waits for their second factor. It holds no organisation
permission; it can create a project where its person holds `project.create`.

## How refusals look

- A caller who cannot read an organisation or project gets 404, so its existence does not
  leak.
- A caller who can read it but lacks the permission for an action gets 403.
- `GET /orgs/{org_id}`, `GET /projects/{project_id}` and every item of
  `GET /orgs/{org_id}/projects` include `my_permissions`, the caller's effective
  permissions; projects also carry `my_role`, the caller's effective project role. The web
  app uses them to show or hide controls and to label the role; the server still checks
  every request.
- Renaming a scan needs `scan.update`. Deleting one needs `scan.delete`, or being the user
  who uploaded it while still holding `scan.create`. Reading and editing a scan's source
  files needs `scan.create`, since the files can hold values the results do not show.
- The tag `live`, the name of a protected branch, the deployment settings and `accept_agent_code`
  need `project.settings.update`. Of the keys, only a person's with the scope `project.settings`
  gives it, and only where their role does.
- [Alerts](getting-started/alerts.md) need `project.settings.update` as well, but only of somebody who
  is signed in on the web: no key sets them up, because they send messages to addresses outside. Who
  hears of an alert is shown only to somebody who may set them up.
- The lines of code between two versions come from the files only for callers with `scan.create`;
  others see lines rebuilt from the settings that were read.
- Viewers can evaluate an unsaved scenario (`POST /scans/{scan_id}/evaluate` needs only
  `scan.read`); saving one needs `scenario.write`.

## Audit log

Every change writes an event with who did it, from which address and when. Owners and admins read them
under the organisation's **Audit log**, filtered by actor and action, or over the
[API](reference/api.md#organisations-teams-and-projects). Superadmins read the events that belong to no
organisation under **Instance administration**, **Audit log**.

| About | Actions |
| --- | --- |
| Organisation and people | `org.created`, `org.updated`, `org.deleted`, `org.member.added`, `org.member.removed`, `org.member.role_changed`, `invite.created`, `invite.resent`, `invite.accepted`, `invite.deleted` |
| Teams | `team.created`, `team.updated`, `team.deleted`, `team.member.added`, `team.member.removed` |
| Projects and access | `project.created`, `project.updated`, `project.deleted`, `project.grants.replaced`, `project.grant.removed`, `project.deployments.updated` |
| Keys and machines | `agent_key.created`, `agent_key.revoked`, `device.approved`, `device.refused` |
| Scans and versions | `scan.created`, `scan.submitted`, `scan.renamed`, `scan.revised`, `scan.restored`, `scan.deleted`, `branch.created`, `branch.updated`, `branch.merged`, `branch.deleted`, `tag.set`, `tag.removed` |
| The running cloud | `cloud_scan.requested`, `cloud_scan.cancelled`, `cloud_reading.stored`, `cloud_reading.deleted` |
| Load, scenarios and benchmarks | `definitions.created`, `definitions.updated`, `scenario.created`, `scenario.updated`, `scenario.deleted`, `benchmarks.imported`, `benchmarks.deleted` |
| Accounts | `user.password_changed`, `user.mfa_enabled`, `user.mfa_disabled`, `password_reset.requested`, `password_reset.completed` |
| Instance | `instance.user.disabled`, `instance.user.enabled`, `instance.user.superadmin_granted`, `instance.user.superadmin_revoked`, `instance.mail.tested`, `instance.ai.updated`, `instance.ai.tested`, `pricing.refresh_requested`, `pricing.import_requested` |

Reading, signing in and trying a scenario without saving it are not in the log.

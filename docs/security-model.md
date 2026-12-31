# Security model

Stackweight reads infrastructure code that may come from anyone who can upload to it, so it
treats every input as hostile. This page describes the controls that are in place: first those of the
engine, which the command line and the server share, then those of the server. To report a vulnerability,
see the [security policy](project/security.md).

## In the engine

- **No execution.** The Terraform parser evaluates HCL itself and never runs `terraform`.
  The Ansible parser reads playbooks and never runs `ansible` or any module. The
  CloudFormation, ARM and Bicep parsers evaluate templates themselves: they never call AWS or
  Azure, never run a macro, the code of a CDK app or the Bicep tools, never download a module or
  linked template, read files only inside the stack and never read environment variables. The
  work, text, nesting, stacks and loops of one template are capped. User regular
  expressions in stacks run with a time limit. Instance counts, loop lengths, string widths
  and set products are capped, and so are the modules and resources of a Terraform root (50,000), the text
  (16 MiB) and the values (500,000) that one Terraform expression makes, the size of a file (5 MiB) and the
  task files of a playbook (5,000).
- **Sandboxed Ansible templates.** Jinja templates render in Jinja's immutable sandbox.
  Lookups (`lookup`, `query`) are never evaluated, so templates cannot read files, the
  environment or the network. Includes, imports, macros and nested loops are refused;
  repetition, concatenation, string methods and filters are size-checked; each render has a
  time budget. A refused template becomes an unknown starting `template blocked`. Files
  outside the stack, including imports and includes that point there, are not read.
- **Kubernetes without tools.** Helm templates and Kustomize overlays are evaluated by
  Stackweight's own code with limits on steps, output size, nesting and regular expressions.
  No plugin, hook or post-renderer runs, no chart or base is downloaded, `lookup` finds nothing,
  and files outside the stack are not read. Values of Secrets are dropped as they are read.
- **Safe archive extraction.** Absolute paths, `..` segments, drive letters and paths that
  resolve outside the extraction root are refused. Symlinks and special files are skipped.
  Entry count, streamed size (counted from real bytes, not headers) and per-entry
  compression ratio are limited. Encrypted entries and corrupt archives are refused. Nested
  archives are recorded, not extracted. A refused archive leaves nothing behind.
- **Safe YAML.** Aliases, alias expansion, nesting and document size are limited, and
  Python object tags are refused. Ansible Vault values become unknowns and their ciphertext
  is not kept.
- **Secrets hidden.** Passwords, tokens, private keys, connection strings and scripts are replaced by `***`
  before a parsed result is written, sent or stored, in every format. The server does it again with
  what an agent sends, so an older agent can't store one. See
  [What is hidden](reference/parsed-stack.md#what-is-hidden). An upload that a project keeps is the code
  itself, with everything in it.
- **Sandboxed expressions.** CEL expressions have limits on source length, nesting and
  evaluation cost, and only an allow-listed set of functions with no I/O.
- **Fuzzing.** Atheris fuzz targets exercise the extractor, YAML loader, expression engine,
  Terraform parser, Ansible parser, CloudFormation, SAM and CDK parsers, ARM and Bicep
  parsers, and the readers of manifests, overlays and charts on every core change and weekly.
- **Supply chain.** CI pins every action by commit SHA and runs Gitleaks, Semgrep,
  pip-audit, `pnpm audit`, CodeQL and OpenSSF Scorecard. Release images are scanned with Trivy, and
  every release can be [verified](verifying-releases.md). New dependency versions wait 7 days before they
  are used. Commits are signed.

## In the server

### Secrets and configuration

- Secrets come from environment variables or from files named by `<NAME>_FILE` (Docker and
  Kubernetes secrets). Setting both is refused. Logs redact fields named like passwords,
  secrets, tokens, keys, cookies and authorization headers, and any agent key in a string.
  An error about a setting names the setting and never prints a value, and a failed database
  statement is reported without its values.
- `SECRET_KEY_ENCRYPTION` holds one or more Fernet keys, separated by commas. Values are
  sealed with the first key and opened with any of them, so a key can be rotated by putting
  the new one first.

### Passwords

- Argon2id through `argon2-cffi` with 64 MiB of memory, 3 iterations and 4 lanes (above the
  OWASP minimum of 19 MiB, 2 iterations, 1 lane, checked on 2026-12-19). A stored hash with
  weaker parameters is replaced at the next sign-in.
- Passwords are 12 to 1024 characters. A wrong password and an unknown email get the same
  answer and take the same time.

### Sessions and cookies

- A session token is 256 random bits. Redis keeps only its SHA-256, with the user, the
  address and user agent at sign-in, and a CSRF token.
- The `sw_session` cookie is `HttpOnly`, `Secure`, `SameSite=Lax` and `Path=/`. A session
  ends after 12 hours without use or 7 days after sign-in (`SESSION_IDLE_HOURS`,
  `SESSION_ABSOLUTE_DAYS`), at sign-out, and when the password changes (every session of the
  user ends).
- Somebody who chooses "Keep me signed in" gets a session of 30 days (`SESSION_REMEMBER_DAYS`) without
  the idle limit. It ends in the same cases.
- A disabled user's sessions stop working at their next request.

### CSRF

- Double-submit token bound to the session: every `POST`, `PUT`, `PATCH` and `DELETE` made
  with the session cookie must send an `X-CSRF-Token` header equal to the `sw_csrf` cookie
  and to the token stored with the session. Comparisons run in constant time. Requests with
  an agent key need no CSRF token because they carry no cookie.

### Rate limits

Counters live in Redis in fixed windows of 15 minutes (`LOGIN_WINDOW_SECONDS`), unless the table says
otherwise:

| What | Limit |
| --- | --- |
| Sign-in | 10 attempts per email and client address (`LOGIN_ATTEMPTS_PER_WINDOW`) |
| Second factor | 5 codes per challenge, 10 per user |
| Password change | 10 per user |
| Password reset | 10 requests per client address and 5 per email; 20 uses of a link per client address |
| Invitation acceptance | 20 per client address |
| Starting a sign-in with a code | 20 in 10 minutes per client address |
| Trying a short code | 20 in 10 minutes per user, and as many per client address |
| Asking whether a code was approved | 20 a minute per attempt |
| Creating projects from the agent | 30 an hour per person |
| Pushes, new comparisons | `AGENT_SUBMISSIONS_PER_HOUR` per key, `CHANGES_PER_HOUR` per caller |
| AI explanations | `AI_REQUESTS_PER_HOUR` per person; 10 test prompts and 30 model lists per administrator |
| Test mails | 10 per administrator |

Keys are hashed before they reach Redis, so emails and addresses are not stored there.

### Second factor

- TOTP secrets are encrypted with Fernet before they are stored. A code is accepted once:
  its 30-second step is recorded in Redis. Ten recovery codes are shown once and stored as
  SHA-256 hashes; each works once.
- After the password, a user with TOTP gets a challenge token valid for 5 minutes
  (`MFA_TOKEN_MINUTES`) instead of a session.
- An organisation can set `require_mfa`. Members without TOTP then get a session that can
  only enrol a second factor, and the organisation answers 403 until they do.

### Single sign-on

- OpenID Connect authorisation code flow with PKCE (S256), a single-use `state` and a
  `nonce`, all kept in Redis for 10 minutes. A `sw_oidc` cookie binds the attempt to the
  browser that started it.
- The ID token signature is checked against the provider's published keys with asymmetric
  algorithms only, then the issuer, audience, authorised party, expiry and nonce. The
  provider must mark the email as verified.
- Accounts are matched by provider identity, then by verified email. A new account is made
  only when an organisation turns on `allow_sso_signup`, and it joins those organisations as
  a member. [Single sign-on](deploy/homelab.md#single-sign-on) has the setup.

### Password resets

- A link works once, for 30 minutes, and a newer request replaces older links. The database keeps only the
  SHA-256 of its token. The answer to a request is the same whether or not the address has an account.
- A reset ends every session of the account. A second factor stays on.

### Agent keys

- Format `swk_<project short id>_<52 base32 characters>` (32 random bytes). The server keeps
  the visible prefix and a SHA-256 of the key, compares hashes in constant time, and records
  the last use and address. Keys expire after 90 days by default, 365 at most, and can be
  revoked. The plaintext is shown once.

### Signing in with a code

- A machine without a browser gets a personal key the way RFC 8628 describes. The long code has 256
  random bits. The short one has 8 characters from 25 that cannot be mistaken for one another
  (about 37 bits). PostgreSQL keeps only the SHA-256 of both. They work for 10 minutes and once.
- The page address holds no code, so a link somebody sends cannot approve anything: the person types
  the code their own machine shows, and sees that machine's name and address before deciding.
- Only a signed-in person can approve, with a CSRF token, never a key. Somebody with an
  authenticator app has to give a fresh code each time, and that code works once.
- The key is made when the machine collects it, so it is never stored, not even for a moment. It is
  named after the machine, expires (90 days by default, 365 at most), is listed in the account and
  can be revoked there. A person can have 50.
- The key acts for the person within fixed scopes and never holds more than the person does at that
  moment. A disabled account's keys stop at their next request. Changing a password does not revoke
  them; revoke the key of a machine you lost.
- Changing projects is a scope of its own, `project.settings`. The machine has to ask for it
  (`stackweight login --allow-changes`), and the person has to tick a box that starts empty. The box is
  only there for somebody whose role may change a project, and the server refuses the scope to
  everybody else. The role is checked again with every change. A project's own key cannot have it.
- Such keys are listed on the Access page of each project they may change. Whoever manages the
  project's keys can take the scope away there. The audit log has the person's name for each change,
  whether a sign-in allowed changes, and who took the scope away.

### Keys on your machine

- `stackweight login` keeps the key in the operating system's keyring. Without a keyring it uses a file
  only when you say so. That file is made with mode 0600, and refused when others can read it.
- A key is never printed or logged, and never written to `.stackweight` or to `servers.json`, which holds
  whose key it is, when it ends and how to reach the server.
- A project's files name its server, and a pull request can change them. So a key from the environment goes
  only to the server in `STACKWEIGHT_AGENT_URL` or to one this machine signed in to, and a key of the
  keyring only to the server it was made for. Redirects are not followed.
- The server is reached over HTTPS. Plain HTTP is allowed only to this machine itself.
- A sign-in sends the machine's host name, or what `--name` says, so that you can tell your terminals apart.
- A terminal's key can push scans, read results and change branches and tags. It cannot change a project's
  settings unless the person allowed that (below), and never its members or keys.

### What leaves your machine

- `stackweight scan` in a connected project sends the parsed system and the load definition, and gets a price back. The
  server works it out and stores nothing. `push` sends the same, with your message, and it is kept. `--offline` sends
  nothing.
- The parsed system has the resources, their settings, their links, and file names with line numbers. It has no code,
  comments, variable files or state files.
- Passwords, private keys, tokens and API keys are [hidden](reference/parsed-stack.md#what-is-hidden) while the code is
  read, before anything is stored or sent, also on the machine itself. They are hidden once more as a push or a
  comparison leaves, and in what `pull` brings from a server with older scans. A secret under an ordinary name
  can't be told from other text. Keep secrets out of the code.
- `--with-code` sends the code files as well, only when a maintainer allowed it. Value files, state files, `.env` files
  and vaults stay, and so does every file with a password, key or token written in it. The push names those.
- `.stackweight/history` holds the same parsed systems and ignores itself in git. It never holds a key.

### Comments on pull requests

`stackweight scan --comment` runs in your build and writes to GitHub or GitLab from there. A Stackweight server has no
token for your repository.

- The token goes to the API address that the build gives, over HTTPS only. Redirects are not followed, and the token is
  never printed.
- A comment is changed only when its author is the one the token writes as. A copy of the hidden mark in somebody
  else's comment does nothing.
- Names from the code are escaped: no links, mentions, references, HTML, commands or invisible signs.
- Code of a fork under `pull_request_target` is refused before anything is read, because such a build holds your
  secrets.

### Access control

- Permissions, not role names, are checked in the service layer. The role table is tested
  row by row against the design.
- A caller who cannot read an organisation or project gets 404; one who can read it but lacks
  the action gets 403. Project grants count only while the user is a member of the
  organisation; removing a member removes their team memberships and direct grants.
- A project's agent keys act on that project only: `scan.submit` by default, and more when created
  with the scopes `results.read`, `scans.manage`, `history.write` or `security.scan`. Superadmins hold only instance
  permissions.
- Every change to organisations, members, invitations, teams, projects, grants, agent keys,
  branches, tags, deployment settings, passwords and second factors writes an audit event with the actor, address and user agent.

### Reading the running cloud

- Off by default, twice: the container only starts with a compose profile, and each project has to switch its map on.
- The scanner is the only part that talks to a cloud. It has neither the database, Redis nor the encryption key. Its key does one
  thing, in one project or in all of them: take scans, get their sign-in, and send what they read.
- A sign-in that a maintainer sets on the project's page is kept on the server. With OpenID Connect that is no secret: the server
  signs a token for one cloud, one project and one environment, which lasts 20 minutes, and the cloud gives a read-only access for it.
  A stored key is sealed with `SECRET_KEY_ENCRYPTION` and never shown again. A sign-in in the scanner's own settings never gets
  to the server.
- Only the scanner that took a scan gets the sign-in, only of that scan's project and environment, and only while it runs. The first
  time in each scan is in the audit log. So whoever holds a scanner key can read the clouds that its projects sign in to, and gets
  a stored key as it is: keep it like the sign-ins, and prefer OpenID Connect, where nothing lasting can be taken.
- A key for all projects gets only work that has a sign-in of the project, so a project can't have another one's account read.
- The keys that sign tokens are made by the server, sealed the same way, and replaced every 90 days. Whoever has both the database and
  `SECRET_KEY_ENCRYPTION` can sign tokens that the clouds accept. After a leak of both, remove the trust in the clouds.
- `/api/v1/cloud-identity/` is open to anybody, as the clouds need it. It has the server's address and its public keys.
- The server names clouds and regions, both checked against a fixed form. It can't send a command or an argument, and cloudg is
  started without a shell.
- cloudg does not get the scanner's own keys, and what it says when it fails has secrets hidden before it is kept.
- The running cloud is never sent to an AI provider, also not when AI explanations are on.
- A result is checked against its schema, limited in size also after unpacking, and kept only when complete.
- The scanner accepts plain HTTP only to a host name without a dot, which is a container on the same network. The sign-ins go the
  same way, so that network has nothing on it but the server and the scanner.

### Uploads, jobs and exports

- Zip uploads and agent payloads are size-limited while they are read. Agent payloads are
  checked against the `ParsedStack` schema with unknown fields refused, and each agent key
  is limited to `AGENT_SUBMISSIONS_PER_HOUR` submissions. Every other request body is limited
  to `MAX_REQUEST_BODY_BYTES` (10 MiB by default), counted while it is read.
- A push sends results. Code is refused unless a maintainer turned `accept_agent_code` on for the
  project. Its paths are checked like those of an archive, it is stored like a kept upload, and only
  people with `scan.create` can read it. An error or audit event never repeats a file's content.
- A push is stored whole or not at all, and only when it follows the newest scan of its branch, so
  two people cannot overwrite each other without noticing.
- Parse jobs run in Dramatiq workers with a time limit (`PARSE_TIMEOUT_SECONDS`, 300 by
  default). A failed scan records a plain message, never a trace or file contents. Scan
  progress streams close after 30 minutes.
- CSV exports prefix text cells that spreadsheets would run as formulas.
- A price refresh that loses more than 20 percent of a service's rows is refused unless
  forced, and the active prices stay in place.

### Alerts

- Only maintainers set alerts up. Others who can read the project see the rules and what was raised, not who hears of it.
- The address of a webhook or Slack channel and the signing key are encrypted like every other stored secret. The API
  shows only the host of the address, and a signing key once. Neither is in a log, an audit event or an error.
- An address has to be HTTPS on a host whose every IP address is public. That is checked when it is saved and again for
  each message, on the address the connection then uses, so a name that changes its mind reaches nothing. Redirects and
  proxies are not used. A message gets 10 seconds, and of the answer only the status is read.
- A webhook's body is signed with HMAC-SHA256 together with the time.
- Mail goes to members of the organisation who may read the project at that moment, as plain text. Slack messages are
  escaped, so a name in the code can't mention anybody or add a link.
- A message holds the project's name, the figures, the reason and links to this server. No resource list, no code.

### Docker Compose deployment

- The API, the workers, the scheduler and the web app run as a non-root user with a read-only root
  filesystem, all capabilities dropped and `no-new-privileges`. The workers and the scheduler have a
  memory limit (`WORKER_MEM_LIMIT` and its siblings).
- The worker, PostgreSQL and Redis sit on an internal network with no route to the
  internet, so a parse job cannot reach out. The scheduler is on that network only, too.
- Passwords and keys reach the containers as files, not as variables that `docker inspect` shows.
- The [Komodo stack](deploy/komodo.md) trades some of this for simplicity: one network for all, secrets
  in the environment and no extra hardening.
- The optional `tls` profile puts Caddy in front to terminate TLS, and it sets
  `X-Content-Type-Options`, `Referrer-Policy` and `X-Frame-Options`. The server sets
  `Secure` cookies, so it must be reached over HTTPS (or on `localhost`).

### What the server sends out

Nothing leaves the server on its own except requests for public price lists. There is no telemetry and no
update check. Everything else is off until you set it up:

| Who | To | When |
| --- | --- | --- |
| Pricing worker | The providers' price lists; the [hosts](deploy/homelab.md#prices) | Every night, and when somebody pulls prices |
| API | Your identity provider | Single sign-on is set up |
| API | Your mail server or Resend | Mail is set up |
| API | Your mail server, Slack or a webhook: what an [alert](#alerts) says | A maintainer set up alerts in a project |
| API | The AI provider: computed results only, never files | An administrator and the organisation turned it on. See [what is sent](deploy/ai-explanations.md#what-is-sent) |

### Web app

- Every page gets a Content-Security-Policy with a fresh nonce, so only the app's own
  scripts run, and `frame-ancestors 'none'`. Over HTTPS the app also sends
  `Strict-Transport-Security`. `X-Content-Type-Options`, `Referrer-Policy`,
  `X-Frame-Options`, `Cross-Origin-Opener-Policy` and a `Permissions-Policy` that turns off
  camera, microphone, location and payment features are set on every response. See
  [the web app guide](getting-started/web.md#security-headers).
- The app sends a browser without a session cookie to sign-in before a signed-in screen
  renders; the API checks the session on every request.

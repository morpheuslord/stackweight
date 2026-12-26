# Email

Stackweight sends mail for four things: invitation links, "Forgot it?" password reset links,
[alerts](../getting-started/alerts.md) and test messages. Mail is optional. Without it, an administrator copies each invitation link
by hand, the sign-in page tells people who forgot their password to ask an administrator, and
the administrator resets it with `stackweight-server reset-password`.

Pick one provider with `MAIL_PROVIDER`:

| `MAIL_PROVIDER` | What it uses | Good for |
| --- | --- | --- |
| `none` | nothing | Trying Stackweight, or a server only you use |
| `gmail` | Google's SMTP server with an app password | A homelab with a Gmail or Google Workspace account |
| `resend` | The [Resend](https://resend.com) HTTP API | Mail from your own domain, no SMTP port needed |
| `smtp` | Any SMTP server | Your own mail server, a relay, or another mail service |

Every setting is listed in [Server configuration](../reference/server-configuration.md#outgoing-mail).

Where they go depends on the deployment:

- In the [Komodo stack](komodo.md), put all of them in the stack's Environment box and redeploy.
- In the [Docker Compose deployment](homelab.md), put plain settings in `.env`. Write the password to
  `secrets/smtp_password`, or the Resend key to `secrets/resend_api_key`, and make it readable
  (`chmod 644`; the folder keeps others out). In `compose.yaml`, uncomment the matching `..._FILE` line,
  the entry under `x-server-secrets`, and the two lines under `secrets:` at the end. Then run
  `docker compose up -d`. The examples below show the setting in its plain form.

## Gmail or Google Workspace

Google lets programs send through `smtp.gmail.com` with an *app password*, a separate
16-character password that works only for mail and can be revoked on its own. The account
password does not work here.

1. Sign in to the Google account that should send the mail. A dedicated account (such as
   `stackweight.yourname@gmail.com`) keeps your own account out of it.
2. Turn on 2-Step Verification: [myaccount.google.com/security](https://myaccount.google.com/security),
   then *How you sign in to Google*, then *2-Step Verification*. App passwords exist only on
   accounts with it on.
3. Open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords), type
   a name such as `Stackweight` and press *Create*. Copy the 16 letters Google shows; the
   spaces do not matter. On a Workspace account, an administrator may have to allow app
   passwords first.
4. Set:

    ```sh
    MAIL_PROVIDER=gmail
    SMTP_USERNAME=stackweight.yourname@gmail.com
    SMTP_PASSWORD=abcdefghijklmnop          # or SMTP_PASSWORD_FILE=/run/secrets/smtp_password
    MAIL_FROM=Stackweight <stackweight.yourname@gmail.com>   # optional
    ```

The host (`smtp.gmail.com`), port (587) and STARTTLS are filled in for you. `MAIL_FROM`
defaults to `SMTP_USERNAME`; Gmail rewrites any other sender to the account's address unless
that address is set up under *Send mail as* in Gmail. Gmail limits how many messages an
account sends per day (about 500 for Gmail, more for Workspace), far above what invitations
and resets need.

## Resend

Resend sends over HTTPS, so the server needs no outgoing SMTP port, and mail comes from your
own domain.

1. Create an account at [resend.com](https://resend.com).
2. Add your domain under *Domains* (a subdomain such as `mail.example.com` keeps it apart
   from your other mail), then add the DNS records Resend shows (SPF, DKIM and the return
   path) at your DNS provider. Wait until Resend marks the domain *Verified*.
3. Under *API Keys*, create a key with *Sending access* only, limited to that domain.
4. Set:

    ```sh
    MAIL_PROVIDER=resend
    RESEND_API_KEY=re_xxxxxxxx               # or RESEND_API_KEY_FILE=/run/secrets/resend_api_key
    MAIL_FROM=Stackweight <stackweight@mail.example.com>
    ```

`MAIL_FROM` must be an address on the verified domain; otherwise Resend refuses the message
and the test message shows Resend's reason.

## Any SMTP server

```sh
MAIL_PROVIDER=smtp
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_SECURITY=starttls     # starttls (587), tls (465) or none
SMTP_USERNAME=stackweight
SMTP_PASSWORD=...          # or SMTP_PASSWORD_FILE
MAIL_FROM=Stackweight <stackweight@example.com>
```

Leave out `SMTP_USERNAME` and `SMTP_PASSWORD` for a relay that needs no sign-in. Use
`SMTP_SECURITY=none` only for a relay on a network you trust, since the messages carry
sign-in links. Settings from older releases (`SMTP_FROM`, `SMTP_STARTTLS`) still work.

## Check that mail works

The server refuses to start when a provider is missing a setting, and its log says which.
Once it runs, send a test message in one of three ways:

- In the web app: **Instance administration**, **Mail**, **Send test email**. The tab also shows the
  provider, the sender and the host in use.
- Over the API: `POST /api/v1/admin/mail/test` with `{"to": "you@example.com"}` (or `{}` for
  your own address). The answer says whether the provider took the message and, if not, why.
- From the command line, in the server container:

    ```sh
    docker compose exec server stackweight-server mail test --to you@example.com
    ```

    ```text
    Sent a test message to you@example.com through gmail.
    ```

Ten tests may be sent in 15 minutes. When it did not work, the answer names the reason:

| Message | What to do |
| --- | --- |
| `Mail is not configured. Set MAIL_PROVIDER and its settings.` | The settings did not reach the container. Run `docker compose up -d` after changing `.env`; a restart does not read it again |
| `The mail server refused the user name or password (code 535).` | For Gmail, use an app password, not the account's own. For others, check `SMTP_USERNAME` and the password |
| `The mail server refused the sender address` | `MAIL_FROM` has to be an address this account may send from |
| `Could not connect to smtp.example.com:587 in time.` | Check the host, the port and `SMTP_SECURITY`. The network may also block outgoing SMTP, which Resend does not need |
| `The mail conversation failed` | `SMTP_SECURITY` does not fit the port: `starttls` for 587, `tls` for 465 |

If the test says the message was sent but nothing arrives, look in the spam folder and, for
your own domain, check its SPF and DKIM records.

## Password resets

With mail on, the sign-in page shows *Forgot it?*. It emails a link that works once, for 30
minutes, and only for accounts that sign in with a password (single sign-on accounts reset
their password at their identity provider). The answer is the same whether or not the
address has an account, so the form cannot be used to find out who has one. A reset ends
every session of the account, and a second factor, if the account has one, stays on.

Without mail, an administrator resets a password on the server:

```sh
docker compose exec server stackweight-server reset-password --email person@example.com
```

It asks for the new password, or with `--link` prints a one-time reset link to pass on:

```text
Reset link for person@example.com, valid once for 30 minutes:
https://stackweight.example.com/reset-password?token=...
```

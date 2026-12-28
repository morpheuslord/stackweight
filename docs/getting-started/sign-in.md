# Sign in from a terminal

Scanning, comparing and recording work on your machine alone. Sign in when the scans should also reach your
team's server.

```console
$ stackweight login https://sw.example.com
The page https://sw.example.com/activate is open.
Type this code there:   BRWT-X27B
Signed in as editor.
```

The page opens in your browser. Type the code from the terminal and choose **Allow**. The page never fills
the code in from a link. If somebody sends you a link that asks for a code you didn't start yourself, don't
use it. A code works for 10 minutes and once.

The first time, name the server. Later commands know it from the project or from your last sign-in.

## A machine without a browser

On a server you reach over SSH, add `--code`. Nothing opens there. Open the address on your phone or
laptop and type the code:

```console
$ stackweight login https://sw.example.com --code
Open https://sw.example.com/activate
Type this code there:   BRWT-X27B
Signed in as editor.
```

## In CI

Nobody is there to type a code, so give the job a project's key. Make one in the web app under
**History**, then **Agent**, keep it in your CI system's secret store, and set both variables:

| Variable | Meaning |
| --- | --- |
| `STACKWEIGHT_AGENT_URL` | The server the key is for |
| `STACKWEIGHT_AGENT_KEY` | The key |
| `STACKWEIGHT_AGENT_KEY_FILE` | A file that holds the key, instead of `STACKWEIGHT_AGENT_KEY` |

The address is needed as well. A project's files say which server it is on, but files can be changed in a
pull request. So they alone never decide where a key is sent. `login` isn't needed in CI.

You can also sign in with such a key on a machine: `stackweight login https://sw.example.com --key` asks for
it without showing it, or reads it from standard input. Never write a key on the command line; it would stay
in the shell's history.

## Who am I?

```console
$ stackweight whoami
editor
  Server   https://sw.example.com
  Key      ana-laptop, until 2027-03-25
  Kept in  operating system keyring
  May      change branches and tags, read results, push scans
```

This asks the server, so it also shows whether the key still works. `--all` lists every server you are signed
in to, and `--json` is for scripts:

```console
$ stackweight whoami --all
https://sw.example.com   editor, until 2027-03-25
```

You can be signed in to several servers. Each has a key of its own, and a project uses the one for its server.

## Sign out

```console
$ stackweight logout
Signed out of https://sw.example.com.
```

The key is removed from this machine and stops working on the server. If the server can't be reached, the
command says so and tells you until when the key works. `--all` signs out everywhere.

Lost a laptop? In the web app, open **Account**, then **Connected terminals**, and choose **Disconnect**.

## Where the key is kept

In your operating system's keyring: Keychain on macOS, Credential Manager on Windows, Secret Service or KWallet
on Linux. A key is never printed, never written to a log and never put into `.stackweight`.

On a Mac, the one-file executable and the Homebrew install are not signed by Apple, so after an upgrade macOS can
ask for your password once before the new version reads the key. Choose **Always Allow**.

Many servers have no keyring. The command then asks whether a file is fine, or you name one with
`--key-file ~/.config/stackweight/key`. Only you can read that file. If its rights are opened up later, the
key is refused until you close them again with `chmod 600`.

What is no secret, such as whose key it is and when it ends, is in `servers.json` in the configuration
folder: `~/.config/stackweight` on Linux, `~/Library/Application Support/stackweight` on macOS and
`%APPDATA%\stackweight` on Windows.

## What a signed-in terminal may do

It acts as you, and never does more than you may do yourself at that moment. It can push scans, read results,
and change branches and tags. It can change projects only when you allowed that at the sign-in, as the next
section shows. It can never delete a project or change its members and keys. In the web app it goes by the
name of your machine; `stackweight login --name build-box` gives it another.

Its key ends after 90 days. Then sign in again; the old key on that machine is replaced.

## Let a terminal change projects

The name of a project, its settings and deployments, and which scan is live are a maintainer's to change. To do
that from a terminal, sign in for it:

```console
$ stackweight login --allow-changes
The page https://sw.example.com/activate is open.
Type this code there:   KTRM-9WQD
Signed in as ana.
This terminal may change projects, where you may.
```

The page then has a box, **Also let it change projects**. It is empty until you tick it, and it is only there
when your role lets you change a project. Your role is looked at again with every change, so the terminal loses
the right when you do.

`stackweight whoami` says `change projects` when a terminal may. To take it back:

- Sign in again without `--allow-changes`.
- Or open **Account**, then **Connected terminals**, where such a terminal says `It may change projects`, and
  choose **Disconnect**.
- A maintainer sees it on the project's **Access** page. **Stop its changes** ends the right for every project
  of that person; the terminal goes on sending and reading scans.

The audit log names the person for every change, and records who took the right away.

A project's own key, as a CI job uses, can never have it.

## Change a project from the terminal

```console
$ stackweight project show
shop
  Server   https://sw.example.com
  Branch   main
  Deployments, the base first
    base      Terraform   ./infra     live
    staging   Terraform   ./staging   live
```

- `stackweight project deployment staging --copy` makes it a copy with a total of its own. `--live` takes it
  back, `--rename`, `--cluster` and `--first` change its name, its cluster and its place.
- `stackweight project load` lists the versions of the load. `--restore 3` brings one back into your load
  file, and your next push records it.
- `stackweight project rename "Photo shop"` gives the project another name.

The change is kept in `.stackweight` and counts from the next scan. The server is told as well when this terminal
[may change projects](#let-a-terminal-change-projects). When it may not, the command says what to do:

```console
$ stackweight project deployment staging --copy
staging is a copy now.
note: the server was not told: you may not do this in this project: This agent key's scopes do not allow this action. It is kept here.
Sign in for it with stackweight login --allow-changes, and run this again.
```

If your role is the reason, it says so, and a maintainer can make the same change in the web app under
**Deployments**.

## When it doesn't work

| Message | What to do |
| --- | --- |
| `the server URL must use https` | Use the server's `https://` address. Plain `http://` works only for a server on your own machine, with `--allow-http`. |
| `this machine has no keyring to keep the key in` | Add `--key-file FILE`, or set the two variables in CI. |
| `STACKWEIGHT_AGENT_KEY is set, but not for which server` | Set `STACKWEIGHT_AGENT_URL` as well. |
| A certificate error | Your server uses a private certificate authority. Give its file with `--ca-bundle`. It is remembered. |
| The code is refused | It is older than 10 minutes or was used. Run `stackweight login` again. |

# Alerts

An alert tells you when the price or the load of a project moves further than you want, without anybody looking. It
goes to mail, to Slack or to a program of your own.

Alerts look at the newest scan of the main branch. What somebody tries out on another branch raises none. For a pull
request, use [a comment and a limit](pull-requests.md).

![The Alerts page: what is watched, where messages go and what was raised.](../assets/screenshots/alerts-light.png)

## Set one up

You need to be a maintainer of the project.

1. Open the project and choose **Alerts**.
2. Under **Where they go**, press **Add a place**. Choose mail, Slack or a webhook, and save it.
3. Press **Send a test**. The page says at once whether it arrived.
4. Under **What to watch**, press **New alert**. Choose what to watch and the limit.

Every alert of the project goes to every place that is on. An alert that is true already is sent at once.

## What can be watched

| Alert | It begins when | It is over when |
| --- | --- | --- |
| The price goes up | The total rises by more than an amount, or a percentage, in one step | The total is back to where it was, give or take the limit |
| Over a budget | The total is over the amount | It is within the amount again |
| Too few users | The system holds fewer users than you say, or than the load definition asks for | It holds enough |
| Another part breaks first | A different part, or a different limit of it, is full first | The earlier one is first again |
| Old prices | A price list the project uses is older than the days you say | A newer one was read |
| A scan failed | The newest scan could not be read or priced | A later scan worked |

A step is one scan, one price pull or one change of the load. A price that creeps up below the limit each time raises
nothing: add a budget for that.

Alerts are looked at after every scan, price pull and change of the load, and once an hour. A figure that is not known
raises nothing and ends nothing. A total with parts that have no price is the total of the others.

### One message for one cause

An alert is sent once when it begins and once when it is over, however many scans come in between. When a price goes up
twice, those are two causes and two messages. Changing the limit starts the alert afresh.

## Where they go

### Mail

Enter the addresses of members of your organisation. Somebody who loses access to the project gets no more mail from
it. The server needs [mail](../deploy/email.md) to be set up.

### Slack

1. In Slack, make an app with an **incoming webhook** for the channel.
2. Copy its address. It starts with `https://hooks.slack.com/services/`.
3. In Stackweight, choose **Slack** and paste it.

Mattermost, Rocket.Chat and others that take Slack's format work as well.

### A webhook of your own

Stackweight sends a `POST` with JSON to your address:

```json
{
  "id": "01a2b1f2-6e0a-7c1e-9f7e-6d1f0a4f2b11",
  "type": "alert.opened",
  "project": {"id": "01a2ae0c-59b5-753d-a600-f8495833c689", "name": "Shop"},
  "alert": {
    "id": "01a2b1f2-6df1-7a55-8d1b-7b5c2f3f7a10",
    "kind": "budget",
    "title": "Over the budget: $1,449 a month, and $1,400 is planned",
    "detail": "Scan 2, A third API server. +$76, mostly api-3 added.",
    "ending": null,
    "facts": {"after_usd": "1449.02", "budget_usd": "1400"},
    "scan": 2,
    "opened_at": "2026-12-25T20:24:10.120000+00:00",
    "closed_at": null
  },
  "url": "https://sw.example.com/acme/p/shop/scans/01a2ae0c-59b5-753d-a600-f8495833c689"
}
```

`type` is `alert.opened`, `alert.closed` or `test`. `alert.id` is the same when it begins and when it is over. `kind` is
`cost_rise`, `budget`, `users`, `first_limit`, `old_prices` or `scan_failed`. Amounts in `facts` are text, so that no
digit is lost.

Answer with a status from 200 to 299 within 10 seconds. Anything else counts as not taken.

**Check the signature.** When you save the webhook you get a signing key, once. Every request has three headers:

| Header | Meaning |
| --- | --- |
| `X-Stackweight-Timestamp` | When it was sent, in seconds since 1970 |
| `X-Stackweight-Signature` | `v1=` and the HMAC-SHA256, in hex, of the timestamp, a full stop and the body, made with the key |
| `X-Stackweight-Delivery` | Its id, the same when it is tried again |

```python title="receive.py"
import hashlib
import hmac
import time


def is_genuine(key: str, headers: dict[str, str], body: bytes) -> bool:
    sent = headers["X-Stackweight-Timestamp"]
    if abs(time.time() - int(sent)) > 300:
        return False
    mine = hmac.new(key.encode(), sent.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"v1={mine}", headers["X-Stackweight-Signature"])
```

Use the body as it arrived, before anything reads it as JSON. A message can arrive twice when your answer got lost: skip
a delivery id you have seen.

Lost the key? Choose **New signing key** in the menu of the webhook. The old one stops at once.

### Which addresses are allowed

Only `https://` addresses on the public internet. An address in the server's own network is refused, also when a name
points there later. Redirects are not followed. For a service at home, use its public name.

## When one doesn't arrive

Open **History** on the Alerts page. It lists every alert, how it ended, and each message:

| Status | Meaning |
| --- | --- |
| sent | The receiver took it |
| waiting | It is tried again: after 30 seconds, 2 minutes, 10 minutes, 1 hour and 4 hours |
| not sent | It was given up after six tries, or the address answered that it is wrong |
| not needed | It was over before it could be sent, or the receiver was removed |

The reason stands beside it:

| Reason | What to do |
| --- | --- |
| `It answered 404.` | The address was removed on the other side. Enter a new one |
| `It answered 503.` | The other side has trouble. Nothing to do: it is tried again |
| `The host name was not found.` | Check the address, and whether the API container can reach the internet |
| `Its certificate is not valid.` | The other side's certificate has ended or is for another name |
| `The address is on a private network.` | Use an address on the public internet |
| `Mail is not set up on this server.` | Ask an administrator for [mail](../deploy/email.md) |
| `The mail server did not take it.` | An administrator sees why with **Admin > Mail > Send test email** |

Messages are kept for 90 days, alerts for as long as the project.

## With the API

```sh
curl -sS "https://sw.example.com/api/v1/projects/$PROJECT/alerts" \
  -H "Authorization: Bearer $STACKWEIGHT_AGENT_KEY"
```

A key with **Read results** can read the alerts and their history. Setting them up needs a person. The endpoints are in
the [API reference](../reference/api.md#alerts).

## Next

- [Comment on pull requests](pull-requests.md): stop a change before it is merged
- [See what changed between scans](history.md): the reasons in full
- [Security model](../security-model.md#alerts): what is encrypted and what is sent

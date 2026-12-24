# AI explanations

Stackweight can ask an AI model to explain, in plain words, the results it has already
computed for a scan: where the load goes, what makes up the cost, which resources saturate
first and how each action divides across the stack. The feature is optional and **off by
default**. When it is on, members see **Explain** buttons in the scan workspace's Inspector
and a box to ask a question about the scan.

The model only explains. Stackweight computes every price, utilisation and bottleneck
itself; the answer never changes the estimate, and the model is told to say when something
is not in the scan's data.

## Providers

| Provider | Reached at | Key |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api/v1` | an OpenRouter API key |
| Anthropic | `https://api.anthropic.com/v1` | an Anthropic API key |
| OpenAI | `https://api.openai.com/v1` | an OpenAI API key |
| Ollama | the base URL you give, for example `http://ollama:11434` | none |

The hosted providers are only ever called on their official hosts above; the base URL field
applies to Ollama only.

## Turn it on

Two switches, both off to start with:

1. **The instance.** A superadmin opens **Admin settings**, the **AI** tab, picks the provider,
   enters the API key (or Ollama's base URL), picks a model from the provider's list, turns
   *AI explanations* on and saves. **Send test prompt** checks the settings end to end with a
   short fixed prompt that holds no scan data.
2. **Each organisation.** An organisation owner or admin opens the organisation's
   **Settings**, *General*, and turns on *Members can ask AI to explain results*.

The `AI_*` environment variables (see [Server configuration](../reference/server-configuration.md#ai-explanations))
only seed the first default. Once a superadmin saves settings in Admin settings, the saved
ones win. Organisations still opt in either way.

## What is sent

Before the first explanation the web app shows **What gets sent**, the exact text, and
it stays one click away after that. It holds only:

- each resource's address, type, provider, region and size class (such as
  `instance_type=t3.micro`), and whether it is priced, free or unpriced;
- the links between resources;
- the estimate: totals, cost per resource, line items of the resource in focus, coverage
  and the plain reasons parts are unpriced;
- the load results: driver values, utilisation per resource and dimension, ranked
  bottlenecks with their saturation scale, the division of operations per action, and each
  request with its steps, times, bytes and cost;
- the access map: who can reach each resource, and which steps of the load the stack's own
  rules allow or block;
- the question, when someone asks one (up to 500 characters).

It never holds uploaded file contents, any other attribute value (attributes can hold
passwords, user data or keys), variables, file names, people's names or email addresses, or
any credential. Long stacks are cut to the busiest and costliest rows.

## Network access

Only the API container (`server`) calls the provider. Workers, the scheduler and the web
app never do.

- **Hosted providers** need outbound HTTPS (port 443) from the API container to
  `openrouter.ai`, `api.anthropic.com` or `api.openai.com`. Admin settings shows the host
  to allow. Redirects are not followed.
- **Ollama** is reached at the base URL. In the Docker Compose deployment, uncomment the
  `ollama` service in `compose.yaml` and use `http://ollama:11434`. For Ollama on another
  machine in your homelab, use its LAN address, for example `http://192.168.1.20:11434`, and
  make sure Ollama listens on that interface (`OLLAMA_HOST=0.0.0.0`). Only `http://` and
  `https://` are accepted, without a login, query or fragment, and link-local addresses
  (such as cloud metadata at `169.254.169.254`) are refused. Prefer `https://` or a private
  network: the prompt travels in clear text over plain HTTP.

## Limits and logs

- One call may take `AI_TIMEOUT_SECONDS` (45 by default) and ask for at most
  `AI_MAX_OUTPUT_TOKENS` (900) in reply.
- Each person may ask for `AI_REQUESTS_PER_HOUR` (30) explanations an hour. Test prompts
  and model lists are limited per administrator too.
- Logs record the provider, model, topic, prompt length, token counts and duration of each
  call. They never record the prompt, the reply or the key.
- The audit log records `instance.ai.updated` with the names of the fields that changed
  (never the key) and `instance.ai.tested` with the outcome. Organisation changes appear as
  `org.updated` with `settings.ai_explanations`.

## Security notes

- The API key is sealed with `SECRET_KEY_ENCRYPTION` (Fernet) before it is stored, and the
  API only ever returns its last four characters. Rotating `SECRET_KEY_ENCRYPTION` the usual
  way (new key first, old key kept) keeps the saved key readable.
- A key passed in `AI_API_KEY` or `AI_API_KEY_FILE` stays in the environment; prefer entering
  it in Admin settings, or use the file form with a Docker secret.
- Give the key the least it needs: a key used only for Stackweight, with a spending limit at
  the provider.
- Sending scan results to a hosted provider shares your stack's resource names, sizes,
  regions and costs with that provider under its own terms. Use Ollama to keep everything in
  your network.
- Answers are written by a model and can be wrong. The figures on screen are Stackweight's;
  treat the text as a reading aid.

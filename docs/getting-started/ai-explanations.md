# Explain results with AI

When an administrator has set up an AI provider and your organisation has turned
explanations on, the scan workspace can explain its results in plain words. If they are off,
the Inspector says so: *AI explanations are off. An administrator can turn them on in Admin
settings.* [AI explanations](../deploy/ai-explanations.md) says how to set it up.

## Ask for an explanation

1. Open a scan and pick a view: Load, Cost, Bottlenecks, Division or Access.
2. In the Inspector, under **Explain with AI**, press **Explain the load view** (the label
   follows the view). With a resource selected, **Explain this resource** explains that
   resource instead.
3. The first time, Stackweight shows **What gets sent**: the exact text the provider gets.
   Read it, then press **Send**. After that the preview stays one click away under each
   answer.
4. To ask something specific, type it in **Ask about this scan** (up to 500 characters) and
   press **Ask**.

Each answer names the provider and model that wrote it. It explains the figures already on
screen, under the scenario as you have it, including unsaved changes; it never changes the
estimate. When something is not in the scan's data the answer says so.

## What the provider sees

Only computed results: resource addresses, types, providers, regions and size classes, the
links between resources, costs, utilisation, bottlenecks, the division of load, who can reach what,
and why parts are unpriced. Never your uploaded files, other attribute values, variables, secrets or
anyone's email address.

## Limits

Each person can ask for a limited number of explanations an hour (30 unless your
administrator changed it). Answers are written by a model and can be wrong; the numbers in
the workspace are the ones Stackweight computed.

To ask from a script, use the [HTTP API](../reference/api.md#ai-explanations) with a person's session;
agent keys cannot ask.

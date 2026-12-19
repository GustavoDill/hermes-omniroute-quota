---
name: omniroute-quota-check
description: "OmniRoute quota: check, warn below threshold, ask."
version: 0.1.0
tags: [quota, omniroute, providers, limits]
---

# OmniRoute quota check

Upstream provider quota (Claude, Codex, Gemini, Copilot, ...) behind the OmniRoute router.

## When to use

- The user asks about quota, limits, usage or "how much is left".
- Before a long task (audits, batch delegation, long builds, wide refactors, cron jobs).
- After a 429 / "rate limit" / "quota exceeded" error from the model.

## How

Call `omniroute_quota` (cached 3 min; pass `refresh: true` only when a decision depends on it).
Read `low[]` first; `providers[].windows[].remaining_pct` gives every window. `problems[]` explains
missing data. Never invent a number for a provider listed as unavailable.

A `[OmniRoute quota alert]` block may arrive in the user's turn automatically. Pass it on in one
line: "Your quota is below 10% for claude (session) in OmniRoute. It resets in 2h 10m."

## Conduct by remaining %

| remaining | do |
|---|---|
| ≤ threshold (default 10%) | Warn the user. Ask before any medium or long task. |
| ≤ 5% | Short essential replies only, unless the user says go ahead. |

Never lower quality to save quota. Offer: split the task, or switch to a provider/model that has
quota left (name it from `providers[]`), then wait for the user's choice.

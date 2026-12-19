# OmniRoute Quota — Hermes plugin

Shows the remaining quota of every upstream provider account behind an
[OmniRoute](https://github.com/cheaper-inference/OmniRoute) router (Claude Code, OpenAI Codex,
Gemini, Copilot, Mistral, ...) inside Hermes, and lets agents check it and warn when it runs low.

| Surface | What |
|---|---|
| Desktop / Webapp page | **OmniRoute Quota** in the sidebar: a section per provider, one card per account, a bar and "% left" for each window, reset countdown, plan badge, and a summary strip (available / low / exhausted / no data) |
| Status chip | Lowest window, e.g. `OR claude 31%` |
| Agent tool | `omniroute_quota` (JSON: `providers[]`, `low[]`, `key_limits[]`, `problems[]`) |
| Auto-warning | `pre_llm_call` hook tells the agent "Your quota is below 10% for <provider> in OmniRoute" (once per session per state) |
| Slash command | `/omniroute-quota [refresh\|json\|doctor]` |
| CLI | `hermes omniroute-quota status\|doctor\|setup` |
| Skill | `omniroute-quota:omniroute-quota-check` |

## Install from GitHub

```bash
hermes plugins install GustavoDill/hermes-omniroute-quota --enable
hermes omniroute-quota setup --yes      # detect and pin this instance's OmniRoute URL + key
```

Or download the repo and run the installer below.

## Quick install

Extract the zip, then run the installer for your OS (all three call `install.py`, which only
needs Python 3):

| OS | Command |
|---|---|
| macOS / Linux | `bash omniroute-quota/install.sh` |
| Windows (PowerShell) | `powershell -ExecutionPolicy Bypass -File .\omniroute-quota\install.ps1` |
| Any | `python omniroute-quota/install.py` (Windows: `py omniroute-quota\install.py`) |

Options: `--force` (replace an existing install), `--profile NAME`, `--home PATH`, `--no-enable`.

The installer finds the Hermes home the same way Hermes does: `hermes config path`, else
`$HERMES_HOME`, else `%LOCALAPPDATA%\hermes` on Windows or `~/.hermes` on macOS/Linux. It copies the
plugin to `<home>/plugins/omniroute-quota` and runs `hermes plugins enable omniroute-quota`. Then add a
key to `<home>/.env` if doctor found none (see below) and restart the gateway.

After copying, the installer runs **doctor**, which detects this instance's OmniRoute URL and key
and tests them. Then `hermes omniroute-quota setup --yes` pins what works.

Agents: follow `AGENTS.md`. It covers adapting to each instance's URLs, keys, profiles, Docker
networking, reverse proxies and TLS.

## Auto-detection

With nothing configured, the plugin finds OmniRoute by itself, in this order:

1. Plugin settings `base_url` / `key_env` (pinned by `setup`, or set by hand).
2. `OMNIROUTE_BASE_URL` / `OMNIROUTE_URL` env vars.
3. Any `providers.<id>` or `custom_providers[]` entry whose URL or name mentions OmniRoute or port
   20128, with its `key_env`, `${VAR}` reference or inline `api_key`.
4. `model.base_url` when the main model routes through OmniRoute.
5. Common defaults: `omniroute:20128`, `localhost:20128`, `127.0.0.1:20128`, `host.docker.internal:20128`.

Every URL × key pair is tried; the first that answers `/v1/me/status` wins, preferring one that
exposes provider quotas. A reverse-proxy path prefix is kept, and a trailing `/v1` is dropped.

## Configuration

**Key** (in `<hermes home>/.env`, read fresh on every check, so no restart is needed after changing it):

- `OMNIROUTE_API_KEY=<client key>`. This key needs the **`self:account-quota`** self-service scope
  (OmniRoute dashboard → API Keys → edit key). Without that scope only the key's own spend is shown.
- If `OMNIROUTE_API_KEY` is not set, the plugin falls back to the key of an OmniRoute custom provider
  already configured in Hermes (its `key_env`, a `${VAR}` reference, or `HERMES_CUSTOM_*OMNI*_API_KEY`).
- Optional: `OMNIROUTE_TOKEN=<management token>` (admin view of every connection).

**Settings** (optional):

```bash
hermes config set plugins.entries.omniroute-quota.settings.base_url http://omniroute:20128
hermes config set plugins.entries.omniroute-quota.settings.key_env MY_KEY_VAR      # variable NAME, not the key
hermes config set plugins.entries.omniroute-quota.settings.warn_percent 10
hermes config set plugins.entries.omniroute-quota.settings.auto_warn true
hermes config set plugins.entries.omniroute-quota.settings.verify_tls false        # self-signed HTTPS proxy only
hermes config set plugins.entries.omniroute-quota.settings.timeout_seconds 15
```

## Data sources

1. `GET /v1/me/status` with the client key → `accountQuotas[]` (needs `self:account-quota`).
2. `GET /api/usage/om-usage?format=json` with the client key (needs `allowUsageCommand`).
3. `GET /api/usage/provider-limits` + `/api/providers` with `OMNIROUTE_TOKEN`.

The result is cached for 3 minutes in `$HERMES_HOME/cache/omniroute_quota.json`. No secrets are ever
returned to the UI or the agent.

## Uninstall

Run `hermes plugins disable omniroute-quota`, then delete `<hermes home>/plugins/omniroute-quota`
and `<hermes home>/desktop-plugins/omniroute-quota`.

## License

MIT © 2026 Gustavo Arend Dill and Claude Code

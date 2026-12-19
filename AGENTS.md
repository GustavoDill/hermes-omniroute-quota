# Installing omniroute-quota: instructions for agents

Goal: install this plugin into the Hermes instance you run on and wire it to **that instance's own**
OmniRoute router, key and quirks, so it works with no manual editing. Every instance differs: the
router's URL, how the key is stored, the profile, the OS, Docker networking, reverse proxies.
Detect and adapt; never assume this file's example values.

## Ground rules

- Never print, echo, log or paste a key or token value. Refer to keys by **variable name** only.
  Plugin settings store the variable's name (`key_env`), never the value.
- Never invent a URL or key. If detection finds nothing working, ask the user.
- Change config only through `hermes config set …` or `hermes omniroute-quota setup`. Never hand-edit
  `config.yaml`. Only touch `.env` if the user explicitly gives you a key to store; prefer asking them
  to add it.
- Work only in the profile the user named (add `-p <profile>` to every `hermes` command). Never
  restart a gateway you are running inside without telling the user first.

## 1. Learn the instance

```bash
hermes --version
hermes config path            # <HH> = the folder holding config.yaml (add -p <profile> if needed)
hermes config get model       # how this instance reaches its LLM; often OmniRoute itself
hermes plugins list           # existing omniroute-quota install? other quota plugins?
```

Note the OS: Windows uses `py`/PowerShell and the default home `%LOCALAPPDATA%\hermes`; macOS/Linux
use `python3` and `~/.hermes`. If `python3` isn't on PATH, use the Python Hermes runs on.

## 2. Install the files

The zip contains one top-level folder, `omniroute-quota/`.

```bash
python3 omniroute-quota/install.py [--profile NAME] [--force]        # Windows: py omniroute-quota\install.py
```

(`install.sh` and `install.ps1` are thin wrappers around it.) The installer finds `<HH>`, copies the
plugin to `<HH>/plugins/omniroute-quota`, enables it, then runs **doctor** (step 3) and prints the
report. If a copy already exists it stops; use `--force` only after checking with the user that
replacing it is fine. Their settings live in `config.yaml` and survive a reinstall. The plugin uses
only Python's standard library; the web backend uses FastAPI, which Hermes already ships.

## 3. Detect this instance's wiring: `doctor`

```bash
hermes omniroute-quota doctor
# before the gateway has reloaded plugins, the same check from <HH>/plugins/omniroute-quota:
python3 -c "import omniroute_quota_core as c; print(c.render_doctor(c.doctor()))"
```

What doctor reads (all automatic; no values printed):

| Looks at | Finds |
|---|---|
| `plugins.entries.omniroute-quota.settings` | pinned `base_url` / `key_env` (always win) |
| `OMNIROUTE_BASE_URL` / `OMNIROUTE_URL` env | explicit router URL |
| `providers.<id>` and `custom_providers[]` | any provider whose URL or name mentions OmniRoute or port 20128, with its `key_env` or `${VAR}` / inline `api_key` |
| `model.base_url` / `model.provider` | the main model when it routes through OmniRoute |
| `.env` | `OMNIROUTE_API_KEY`, `HERMES_CUSTOM_*OMNI*_API_KEY`, `OMNIROUTE_TOKEN` (admin) |
| fallbacks when nothing is pinned | `omniroute:20128`, `localhost:20128`, `127.0.0.1:20128`, `host.docker.internal:20128` |

It then probes each URL (`/api/health`) and each key (`/v1/me/status`) and prints a
**Recommended** URL + key variable, and whether provider quotas are visible.

## 4. Adapt by case

| Doctor says | Do |
|---|---|
| Recommended …, provider quotas visible | `hermes omniroute-quota setup --yes` to pin it. Done. |
| Recommended … `(add self:account-quota scope)` | Pin it with `setup --yes`, then ask the user to add the self-service scope **`self:account-quota`** to that key (OmniRoute dashboard → API Keys → edit). Or, if they're the OmniRoute admin, put a management token in `<HH>/.env` as `OMNIROUTE_TOKEN`. |
| Keys found: none | Ask the user for their OmniRoute key and have them add `OMNIROUTE_API_KEY=…` to `<HH>/.env` (on Windows, Notepad's BOM is fine). If the key lives in another variable, pin its **name**: `hermes config set plugins.entries.omniroute-quota.settings.key_env MY_VAR`. |
| All URLs unreachable | Ask where OmniRoute runs, then `hermes config set plugins.entries.omniroute-quota.settings.base_url <url>`. Docker quirks: from a container use the compose service name (`http://omniroute:20128`) or `http://host.docker.internal:20128`; from the host use `http://localhost:20128`; for a remote box use its LAN IP or DNS name. |
| A URL answers but every key gets 401/403 | Wrong key or a key for another router. Ask the user to check the key; don't loop through guesses. |
| Behind a reverse proxy (`https://host/omniroute/v1`) | Set `base_url` to the prefix without `/v1` (`https://host/omniroute`); the plugin keeps the path. Self-signed TLS: `…settings.verify_tls false` (tell the user it disables certificate checks). |
| Slow or remote router | `…settings.timeout_seconds 15`. |
| Several OmniRoute routers in config | Doctor ranks them; confirm with the user which one this instance should watch, then pin it. |

After any change, run `doctor` again until it shows a Recommended line, then run `setup --yes` once.

## 5. Tune to the user

```bash
hermes config set plugins.entries.omniroute-quota.settings.warn_percent 10    # their threshold
hermes config set plugins.entries.omniroute-quota.settings.auto_warn true     # per-turn warnings on/off
```

If another quota plugin (`quota`, `quota-watch`) is also enabled, mention it; they don't conflict.

## 6. Activate and verify

1. **Gateway / web backend:** restart once (`hermes gateway restart`, or ask the user to do it from
   the UI if you're running inside that gateway). This mounts `/api/plugins/omniroute-quota/quota`.
2. **Desktop / Webapp page:** Capabilities → Plugins → switch on **OmniRoute Quota** (desktop halves
   are opt-in), then ⌘K → *Reload desktop plugins* if it doesn't appear. The sidebar shows
   **OmniRoute Quota**.
3. **Agent tool, hook and skill:** active in the next new session.
4. Verify:

```bash
hermes omniroute-quota status          # one line per provider account with % left
```

In a new chat, `/omniroute-quota` (or `/omniroute-quota doctor`) should answer.

## 7. Report to the user

Give them:
- the router URL and key **variable** in use, and how they were found (pinned or detected);
- the providers found and the lowest % left;
- the warn threshold;
- anything left for them to do: add the scope, add a key, restart the gateway, switch on the
  desktop toggle.

Offline tests, if you want to run them: `python3 -m unittest discover -s tests` should print `OK`.

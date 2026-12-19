# Changelog

## 0.2.0
- Auto-detects each Hermes instance's OmniRoute URL and key: plugin settings, env vars, `providers` /
  `custom_providers` entries, the main model, then common Docker/localhost addresses. Every URL × key
  pair is tried.
- `hermes omniroute-quota doctor` / `setup` CLI; `/omniroute-quota doctor`.
- Settings: `key_env`, `verify_tls`, `timeout_seconds`. Reverse-proxy path prefixes are kept.
- Cross-platform installer (`install.py`, with `install.sh` / `install.ps1` wrappers) that runs doctor.
- `.env` is read fresh on every check, so a rotated key applies without a restart.

## 0.1.0
- First release: Desktop/Webapp page split by provider, status chip, `omniroute_quota` tool,
  `pre_llm_call` low-quota warning, `/omniroute-quota` command, bundled skill.

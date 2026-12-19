"""OmniRoute quota reader shared by the agent tool, the warn hook and the dashboard backend.

Data sources (all on the OmniRoute router, default http://omniroute:20128):

* ``GET /v1/me/status`` (client API key) -> the key's own spend/token usage, ``limits[]``
  and, when the key has the ``self:account-quota`` scope, ``accountQuotas[]``: one entry per
  upstream connection with normalized windows ``{usedPercentage, remainingPercentage, resetAt}``.
* ``GET /api/usage/om-usage?format=json`` (client API key with ``allowUsageCommand``) -> raw
  ``providers[].quotas`` snapshots. Used as a fallback when ``accountQuotas`` is absent.
* ``GET /api/usage/provider-limits`` + ``/api/providers`` (management token, optional) ->
  every connection's cached quota windows, for admins.

Nothing here raises: every failure becomes a readable ``problems`` entry. Secrets never leave
this module (results carry labels and numbers only).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

DEFAULT_BASE = "http://omniroute:20128"
TIMEOUT = 8.0
CACHE_TTL = 180.0  # seconds a snapshot counts as fresh
PLUGIN_ID = "omniroute-quota"

_lock = threading.Lock()
_mem: dict[str, Any] = {}
_refreshing = threading.Event()


# --------------------------------------------------------------------------- config / secrets

def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def _dotenv() -> dict[str, str]:
    """Read ~/.hermes/.env fresh on every call so a rotated key applies without a restart."""
    out: dict[str, str] = {}
    try:
        for line in (_hermes_home() / ".env").read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            out[k] = v.strip().strip('"').strip("'")
    except Exception:
        pass
    return out


def _secret(name: str) -> Optional[str]:
    """.env file first (current on disk), then the process environment / Hermes secret scope."""
    val = _dotenv().get(name)
    if val:
        return val
    try:
        from hermes_cli.config import get_env_value

        val = get_env_value(name)
        if val:
            return val
    except Exception:
        pass
    return os.environ.get(name) or None


def _config() -> dict[str, Any]:
    try:
        from hermes_cli.config import load_config_readonly

        return load_config_readonly() or {}
    except Exception:
        pass
    try:  # outside Hermes' interpreter (e.g. the installer's Python): read the file directly
        import yaml  # type: ignore

        return yaml.safe_load((_hermes_home() / "config.yaml").read_text(encoding="utf-8-sig")) or {}
    except Exception:
        return {}


_OMNI_HINT = re.compile(r"omni[-_ ]?route|:20128\b", re.I)
_DEFAULT_URLS = ("http://omniroute:20128", "http://localhost:20128", "http://127.0.0.1:20128",
                 "http://host.docker.internal:20128")


def _plugin_settings(cfg: Optional[dict] = None) -> dict[str, Any]:
    cfg = _config() if cfg is None else cfg
    entry = (((cfg.get("plugins") or {}).get("entries") or {}).get(PLUGIN_ID) or {})
    return dict(entry.get("settings") or entry.get("config") or {})


def _root_url(url: str) -> str:
    """Router root: drop a trailing /v1 (or /api/v1) but keep any reverse-proxy path prefix."""
    url = str(url or "").strip().rstrip("/")
    return re.sub(r"(/api)?/v1$", "", url)


def _env_ref(value: Any) -> Optional[str]:
    """'${VAR}' / '$VAR' -> 'VAR'; anything else -> None."""
    m = re.fullmatch(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?", str(value or "").strip())
    return m.group(1) if m else None


def candidates(cfg: Optional[dict] = None) -> list[dict]:
    """Every place this Hermes instance points at OmniRoute, most specific first.

    Each: {base_url, key_env (env var name or None), inline_key (bool), source}. Inline keys are
    referenced by source only; their value is read in _client_key and never returned.
    """
    cfg = _config() if cfg is None else cfg
    s = _plugin_settings(cfg)
    out: list[dict] = []

    def add(url, key_env, source, inline=False, force=False):
        if not url:
            return
        root = _root_url(url)
        if not force and not _OMNI_HINT.search(root + " " + source):
            return
        out.append({"base_url": root, "key_env": key_env or None, "inline_key": inline, "source": source})

    if s.get("base_url"):
        add(s["base_url"], s.get("key_env"), "plugin settings", force=True)
    for var in ("OMNIROUTE_BASE_URL", "OMNIROUTE_URL"):
        if _secret(var):
            add(_secret(var), None, f"env {var}", force=True)

    provs = cfg.get("providers") or {}
    if isinstance(provs, dict):
        for pid, p in provs.items():
            if isinstance(p, dict):
                inline = bool(p.get("api_key")) and not _env_ref(p.get("api_key"))
                kenv = p.get("key_env") or _env_ref(p.get("api_key"))
                add(p.get("base_url"), kenv, f"providers.{pid} ({p.get('name') or pid})", inline)
    for i, p in enumerate(cfg.get("custom_providers") or []):
        if isinstance(p, dict):
            inline = bool(p.get("api_key")) and not _env_ref(p.get("api_key"))
            kenv = p.get("key_env") or _env_ref(p.get("api_key"))
            add(p.get("base_url"), kenv, f"custom_providers[{i}] ({p.get('name') or ''})", inline)
    m = cfg.get("model") or {}
    if isinstance(m, dict):
        inline = bool(m.get("api_key")) and not _env_ref(m.get("api_key"))
        add(m.get("base_url"), m.get("key_env") or _env_ref(m.get("api_key")),
            f"model ({m.get('provider') or 'custom'})", inline)
        if "omniroute" in str(m.get("provider") or "").lower():
            add(m.get("base_url"), m.get("key_env"), "model.provider", force=True)

    seen, uniq = set(), []
    for c in out:
        k = (c["base_url"], c["key_env"], c["inline_key"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq


def settings() -> dict[str, Any]:
    cfg = _config()
    s = _plugin_settings(cfg)
    cands = candidates(cfg)
    base = cands[0]["base_url"] if cands else DEFAULT_BASE
    try:
        warn = int(s.get("warn_percent", 10))
    except (TypeError, ValueError):
        warn = 10
    return {
        "base_url": base,
        "key_env": s.get("key_env") or None,
        "warn_percent": max(0, min(100, warn)),
        "auto_warn": s.get("auto_warn", True) not in (False, "false", "0", 0),
        "verify_tls": s.get("verify_tls", True) not in (False, "false", "0", 0),
        "timeout": float(s.get("timeout_seconds") or TIMEOUT),
    }


def _inline_key(source: str, cfg: dict) -> Optional[str]:
    if source.startswith("providers."):
        pid = source.split(" ", 1)[0][len("providers."):]
        return ((cfg.get("providers") or {}).get(pid) or {}).get("api_key")
    if source.startswith("custom_providers["):
        i = int(source[len("custom_providers["):].split("]", 1)[0])
        return ((cfg.get("custom_providers") or [])[i] or {}).get("api_key")
    if source.startswith("model"):
        return (cfg.get("model") or {}).get("api_key")
    return None


def key_candidates(cfg: Optional[dict] = None) -> list[tuple[str, str]]:
    """[(key, label)] in priority order; labels name the variable/source, never the value."""
    cfg = _config() if cfg is None else cfg
    out: list[tuple[str, str]] = []

    def add(val, label):
        if val and all(val != v for v, _ in out):
            out.append((val, label))

    pinned = _plugin_settings(cfg).get("key_env")
    if pinned:
        add(_secret(pinned), pinned)
    add(_secret("OMNIROUTE_API_KEY"), "OMNIROUTE_API_KEY")
    for c in candidates(cfg):
        if c["key_env"]:
            add(_secret(c["key_env"]), c["key_env"])
        if c["inline_key"]:
            add(_inline_key(c["source"], cfg), f"{c['source']} api_key")
    env = {**dict(os.environ), **_dotenv()}  # file wins over a stale process env
    for name in sorted(env):
        if re.match(r"^HERMES_CUSTOM_.*OMNI.*_API_KEY$", name, re.I) and env[name]:
            add(env[name], name)
    return out


def _client_key() -> tuple[Optional[str], str]:
    keys = key_candidates()
    return keys[0] if keys else (None, "")


def _mgmt_key() -> Optional[str]:
    return _secret("OMNIROUTE_TOKEN") or _secret("OMNIROUTE_MANAGEMENT_TOKEN")


# --------------------------------------------------------------------------- http

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # never replay the bearer to another host
        return None


_openers: dict[bool, Any] = {}


def _opener_for(verify: bool):
    if verify not in _openers:
        import ssl

        ctx = ssl.create_default_context()
        if not verify:  # self-signed reverse proxies; opt-in via settings.verify_tls=false
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        _openers[verify] = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ctx))
    return _openers[verify]


def _get(base: str, path: str, token: Optional[str], timeout: Optional[float] = None,
         verify: Optional[bool] = None) -> tuple[int, Any]:
    if timeout is None or verify is None:
        st = settings()
        timeout = st["timeout"] if timeout is None else timeout
        verify = st["verify_tls"] if verify is None else verify
    headers = {"Accept": "application/json", "User-Agent": "hermes-omniroute-quota/0.2"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, headers=headers)
    return _send(req, timeout, verify)


def _send(req, timeout: float, verify: bool) -> tuple[int, Any]:
    try:
        with _opener_for(verify).open(req, timeout=timeout) as resp:
            raw = resp.read(4_000_000)
            status = resp.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(200_000) if e.fp else b"", e.code
    except Exception as e:  # DNS, refused, timeout
        return 0, {"error": type(e).__name__}
    try:
        return status, json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return status, {"text": raw[:500].decode("utf-8", "replace")}


# --------------------------------------------------------------------------- normalization

_WINDOW_ORDER = ("session", "5h", "daily", "weekly", "7d", "monthly")


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _clamp(v: float) -> float:
    return round(max(0.0, min(100.0, v)), 1)


def _window_from_raw(name: str, q: Any) -> Optional[dict]:
    """Same precedence as OmniRoute's own quotaWindow(): usedPercentage, used/total, remainingPercentage."""
    if not isinstance(q, dict) or q.get("unlimited") is True:
        return None
    used_pct = _num(q.get("usedPercentage"))
    used, total = _num(q.get("used")), _num(q.get("total"))
    rem_pct = _num(q.get("remainingPercentage"))
    if used_pct is None and used is not None and total and total > 0:
        used_pct = used / total * 100
    if used_pct is None and rem_pct is not None and q.get("fractionReported") is not False:
        used_pct = 100 - rem_pct
    if used_pct is None:
        return None
    remaining = rem_pct if rem_pct is not None else 100 - used_pct
    w = {"name": str(q.get("displayName") or name), "used_pct": _clamp(used_pct),
         "remaining_pct": _clamp(remaining), "reset_at": q.get("resetAt") or None}
    if used is not None and total:
        w["used"], w["total"] = used, total
    return w


def _sort_windows(ws: list[dict]) -> list[dict]:
    def key(w):
        n = w["name"].lower()
        for i, tag in enumerate(_WINDOW_ORDER):
            if tag in n:
                return (i, n)
        return (len(_WINDOW_ORDER), n)
    return sorted(ws, key=key)


def _provider_entry(provider: str, label: str, plan: Any, quotas: Any, *, available=True,
                    reason=None, stale=False, fetched_at=None, connection_id=None) -> dict:
    windows = []
    if isinstance(quotas, dict):
        for k, v in quotas.items():
            w = _window_from_raw(k, v)
            if w:
                windows.append(w)
    windows = _sort_windows(windows)
    lowest = min((w["remaining_pct"] for w in windows), default=None)
    return {
        "provider": provider or "unknown",
        "label": label or provider or "unknown",
        "plan": plan if isinstance(plan, (str, int, float)) and str(plan).strip() else None,
        "windows": windows,
        "lowest_remaining_pct": lowest,
        "available": bool(available and windows),
        "reason": reason if not (available and windows) else None,
        "stale": bool(stale),
        "fetched_at": fetched_at,
        "connection_id": connection_id,
    }


def _from_account_quotas(items: list) -> list[dict]:
    out = []
    for a in items or []:
        if not isinstance(a, dict):
            continue
        out.append(_provider_entry(
            a.get("provider"), a.get("label"), a.get("plan"), a.get("quotas"),
            available=a.get("available", True) is not False,
            reason=a.get("reason") or ("no windows reported" if not a.get("quotas") else None),
            stale=a.get("stale", False), fetched_at=a.get("fetchedAt"),
            connection_id=a.get("connectionId"),
        ))
    return out


def _from_om_usage(items: list) -> list[dict]:
    out = []
    for s in items or []:
        if isinstance(s, dict):
            out.append(_provider_entry(s.get("provider"), s.get("provider"), s.get("plan"),
                                       s.get("quotas"), connection_id=s.get("connectionId")))
    return out


def _from_mgmt(caches: dict, connections: list) -> list[dict]:
    by_id = {c.get("id"): c for c in connections or [] if isinstance(c, dict)}
    out = []
    for cid, entry in (caches or {}).items():
        if not isinstance(entry, dict):
            continue
        c = by_id.get(cid, {})
        if c and c.get("isActive") is False:
            continue
        label = c.get("name") or c.get("displayName") or f"Account #{str(cid)[:6]}"
        label = re.sub(r"^([^@\s]{2})[^@\s]*(@.*)$", r"\1***\2", str(label))  # mask emails
        out.append(_provider_entry(
            c.get("provider") or "unknown", label, entry.get("plan"), entry.get("quotas"),
            reason=entry.get("message"), fetched_at=entry.get("fetchedAt"), connection_id=cid))
    return out


def _key_limits(status: dict) -> list[dict]:
    out = []
    for lim in status.get("limits") or []:
        if not isinstance(lim, dict):
            continue
        util = _num(lim.get("utilization"))
        if util is None:
            continue
        scope = lim.get("scope") or {}
        scope_txt = scope.get("value") or scope.get("type") or "global"
        out.append({
            "name": lim.get("label") or f"{lim.get('window')} {lim.get('metric')} ({scope_txt})",
            "metric": lim.get("metric"), "window": lim.get("window"),
            "used": lim.get("used"), "limit": lim.get("limit"),
            "used_pct": _clamp(util * 100), "remaining_pct": _clamp(100 - util * 100),
            "exceeded": bool(lim.get("exceeded")), "reset_at": lim.get("resetAt"),
        })
    return out


# --------------------------------------------------------------------------- fetch

def _status_for(base: str, key: str) -> tuple[int, Any]:
    return _get(base, "/v1/me/status", key)


def _pick_route(s: dict) -> tuple[str, Optional[str], str, list[str]]:
    """(base_url, client_key, key_label, problems). Tries every candidate URL x key; the first pair
    whose /v1/me/status answers 200 wins, preferring one that exposes accountQuotas."""
    cfg = _config()
    urls = list(dict.fromkeys(c["base_url"] for c in candidates(cfg)))
    pinned = bool(_plugin_settings(cfg).get("base_url"))
    if not pinned:
        urls += [u for u in _DEFAULT_URLS if u not in urls]
    keys = key_candidates(cfg)
    problems: list[str] = []
    if not keys:
        return (urls[0] if urls else DEFAULT_BASE), None, "", problems
    reachable, first_ok = [], None
    for url in urls[:6]:
        for key, label in keys[:4]:
            code, st = _status_for(url, key)
            if code == 0:
                break  # host down: skip the other keys for this URL
            reachable.append(url)
            if code == 200 and isinstance(st, dict):
                if isinstance(st.get("accountQuotas"), list):
                    return url, key, label, problems
                first_ok = first_ok or (url, key, label)
        if first_ok and pinned:
            break
    if first_ok:
        return first_ok[0], first_ok[1], first_ok[2], problems
    if not reachable:
        problems.append("OmniRoute unreachable at " + ", ".join(urls[:4]) + ". Set "
                        "plugins.entries.omniroute-quota.settings.base_url to the router URL.")
    else:
        problems.append(f"OmniRoute at {reachable[0]} rejected every key found ("
                        + ", ".join(lbl for _, lbl in keys[:4]) + "). Check the key in .env.")
    return (reachable[0] if reachable else urls[0]), keys[0][0], keys[0][1], problems


_route_cache: dict[str, Any] = {}


def fetch() -> dict:
    s = settings()
    out: dict[str, Any] = {
        "base_url": s["base_url"], "warn_percent": s["warn_percent"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "providers": [], "key": None, "key_limits": [], "source": None, "problems": [],
    }
    mgmt = _mgmt_key()
    # Reuse the last working route while its inputs are unchanged; re-probe otherwise.
    sig = repr((s["base_url"], [lbl for _, lbl in key_candidates()], [c["base_url"] for c in candidates()]))
    cached = _route_cache.get("route")
    if cached and _route_cache.get("sig") == sig:
        base, client, client_src = cached
        code, st = _status_for(base, client) if client else (0, {})
        if client and code != 200:
            cached = None
    if not cached:
        base, client, client_src, probs = _pick_route(s)
        out["problems"].extend(probs)
        code, st = _status_for(base, client) if client else (0, {})
        if client and code == 200:
            _route_cache.update(route=(base, client, client_src), sig=sig)
    out["base_url"] = base

    if not client and not mgmt:
        out["problems"].append("No OmniRoute key found. Set OMNIROUTE_API_KEY in the Hermes .env, or "
                               "configure OmniRoute as a provider in Hermes.")
        return out

    if client:
        if code == 200 and isinstance(st, dict):
            usage = st.get("usage") or {}
            out["key"] = {
                "name": (st.get("apiKey") or {}).get("name"),
                "source": client_src,
                "cost": usage.get("cost"),
                "daily": {k: (usage.get("daily") or {}).get(k) for k in ("costUsd", "requests", "resetAt")},
                "weekly": {k: (usage.get("weekly") or {}).get(k) for k in ("costUsd", "requests", "resetAt")},
                "tokens_month": (usage.get("tokens") or {}).get("totalTokens"),
            }
            out["key_limits"] = _key_limits(st)
            if isinstance(st.get("accountQuotas"), list):
                out["providers"] = _from_account_quotas(st["accountQuotas"])
                out["source"] = "me/status"
        elif code == 0:
            if not out["problems"]:
                out["problems"].append(f"OmniRoute unreachable at {base} ({st.get('error')}).")
            return out
        elif not out["problems"]:
            out["problems"].append(f"/v1/me/status returned HTTP {code}.")

        if not out["source"] and code == 200:
            c2, om = _get(base, "/api/usage/om-usage?format=json", client)
            if c2 == 200 and isinstance(om, dict) and om.get("allowed") is True and om.get("providers"):
                out["providers"] = _from_om_usage(om["providers"])
                out["source"] = "om-usage"

    if not out["source"] and mgmt:
        c1, caches = _get(base, "/api/usage/provider-limits", mgmt)
        if c1 == 200 and isinstance(caches, dict):
            c2, provs = _get(base, "/api/providers", mgmt)
            conns = provs.get("connections", []) if c2 == 200 and isinstance(provs, dict) else []
            out["providers"] = _from_mgmt(caches.get("caches") or {}, conns)
            out["source"] = "management"
        else:
            out["problems"].append(f"Management token rejected by /api/usage/provider-limits (HTTP {c1}).")

    if not out["source"] and out["key"]:
        out["problems"].append(
            "Upstream provider quotas are hidden for this key. In the OmniRoute dashboard → API Keys → "
            f"'{out['key'].get('name') or 'your key'}', add the self-service scope "
            "'self:account-quota' (or set OMNIROUTE_TOKEN to a management token in the Hermes .env).")
    out["providers"].sort(key=lambda p: (p["lowest_remaining_pct"] is None,
                                         p["lowest_remaining_pct"] if p["lowest_remaining_pct"] is not None else 0,
                                         p["provider"]))
    return out


def doctor() -> dict:
    """Diagnose this instance's OmniRoute wiring. Labels only; key values are never returned."""
    cfg = _config()
    s = settings()
    report: dict[str, Any] = {"hermes_home": str(_hermes_home()), "settings": {
        k: v for k, v in s.items() if k != "key_env"} | {"key_env": s.get("key_env")},
        "candidates": candidates(cfg), "keys_found": [lbl for _, lbl in key_candidates(cfg)],
        "management_token": bool(_mgmt_key()), "probes": []}
    urls = list(dict.fromkeys(c["base_url"] for c in report["candidates"]))
    if not _plugin_settings(cfg).get("base_url"):
        urls += [u for u in _DEFAULT_URLS if u not in urls]
    keys = key_candidates(cfg)
    for url in urls[:6]:
        hc, hb = _get(url, "/api/health", None, timeout=4)
        row: dict[str, Any] = {"base_url": url, "health": hc,
                               "is_omniroute": hc == 200 and isinstance(hb, dict) and hb.get("status") == "ok"}
        if hc != 0:
            row["keys"] = []
            for key, label in keys[:4]:
                code, st = _status_for(url, key)
                row["keys"].append({
                    "key": label, "me_status": code,
                    "key_name": (st.get("apiKey") or {}).get("name") if isinstance(st, dict) else None,
                    "account_quotas": len(st["accountQuotas"]) if isinstance(st, dict)
                    and isinstance(st.get("accountQuotas"), list) else None})
        report["probes"].append(row)
    best = None
    for r in report["probes"]:
        for k in r.get("keys", []):
            if k["me_status"] == 200 and (best is None or (k["account_quotas"] is not None and best[1]["account_quotas"] is None)):
                best = (r, k)
    if best:
        report["recommended"] = {"base_url": best[0]["base_url"], "key_env": best[1]["key"],
                                 "provider_quotas_visible": best[1]["account_quotas"] is not None}
    tips = []
    if not keys:
        tips.append("Add OMNIROUTE_API_KEY=<key> to the Hermes .env.")
    if not any(r["is_omniroute"] for r in report["probes"]):
        tips.append("No OmniRoute router answered; set settings.base_url (e.g. http://<host>:20128).")
    if best and best[1]["account_quotas"] is None and not report["management_token"]:
        tips.append(f"Key '{best[1]['key_name']}' works but lacks the 'self:account-quota' scope.")
    report["tips"] = tips
    return report


def render_doctor(r: dict) -> str:
    lines = [f"Hermes home: {r['hermes_home']}",
             f"Settings: warn ≤{r['settings']['warn_percent']}%, auto_warn={r['settings']['auto_warn']}, "
             f"verify_tls={r['settings']['verify_tls']}, pinned key_env={r['settings']['key_env']}",
             "OmniRoute references in config:"]
    lines += [f"  - {c['base_url']}  key={c['key_env'] or ('inline' if c['inline_key'] else '-')}  ({c['source']})"
              for c in r["candidates"]] or ["  (none)"]
    lines.append("Keys found: " + (", ".join(r["keys_found"]) or "none")
                 + f"; management token: {'yes' if r['management_token'] else 'no'}")
    lines.append("Probes:")
    for p in r["probes"]:
        if p["health"] == 0:
            lines.append(f"  - {p['base_url']}: unreachable")
            continue
        lines.append(f"  - {p['base_url']}: health {p['health']}{' (OmniRoute)' if p['is_omniroute'] else ''}")
        for k in p.get("keys", []):
            q = "provider quotas visible" if k["account_quotas"] is not None else "no provider quotas"
            lines.append(f"      {k['key']}: /v1/me/status {k['me_status']}"
                         + (f", key '{k['key_name']}', {q}" if k["me_status"] == 200 else ""))
    rec = r.get("recommended")
    if rec:
        lines.append(f"Recommended: base_url={rec['base_url']} key_env={rec['key_env']}"
                     + ("" if rec["provider_quotas_visible"] else " (add self:account-quota scope)"))
    lines += [f"Tip: {t}" for t in r["tips"]]
    return "\n".join(lines)


def apply_recommended(r: dict) -> list[str]:
    """Pin the working base_url/key_env into plugin settings via `hermes config set`."""
    import shutil
    import subprocess

    rec = r.get("recommended")
    if not rec:
        return ["Nothing to pin: no working URL + key pair was found."]
    exe = shutil.which("hermes")
    if not exe:
        return ["hermes CLI not on PATH; set these manually:",
                f"  hermes config set plugins.entries.{PLUGIN_ID}.settings.base_url {rec['base_url']}",
                f"  hermes config set plugins.entries.{PLUGIN_ID}.settings.key_env {rec['key_env']}"]
    msgs = []
    pairs = [("base_url", rec["base_url"])]
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rec["key_env"] or ""):
        pairs.append(("key_env", rec["key_env"]))
    env = dict(os.environ, HERMES_HOME=str(_hermes_home()))
    for k, v in pairs:
        res = subprocess.run([exe, "config", "set", f"plugins.entries.{PLUGIN_ID}.settings.{k}", v],
                             capture_output=True, text=True, timeout=60, env=env)
        msgs.append(f"{k} = {v}: " + ("ok" if res.returncode == 0 else (res.stderr or res.stdout).strip()[:200]))
    _route_cache.clear()
    return msgs


def _cache_path() -> Path:
    return _hermes_home() / "cache" / "omniroute_quota.json"


def get(max_age: float = CACHE_TTL, force: bool = False) -> dict:
    """Snapshot, reusing one younger than ``max_age`` seconds (memory, then disk)."""
    now = time.time()
    with _lock:
        snap = _mem.get("snap")
        if not snap:
            try:
                snap = json.loads(_cache_path().read_text(encoding="utf-8"))
                _mem["snap"] = snap
            except Exception:
                snap = None
    if not force and snap and now - float(snap.get("_ts", 0)) < max_age:
        return snap
    snap = fetch()
    snap["_ts"] = now
    with _lock:
        _mem["snap"] = snap
        try:
            p = _cache_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(snap), encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass
    return snap


def get_nonblocking(max_age: float = CACHE_TTL) -> Optional[dict]:
    """Cached snapshot right away; refresh in the background when stale. For per-turn hooks."""
    with _lock:
        snap = _mem.get("snap")
    if snap is None:
        try:
            snap = json.loads(_cache_path().read_text(encoding="utf-8"))
            with _lock:
                _mem["snap"] = snap
        except Exception:
            snap = None
    stale = not snap or time.time() - float(snap.get("_ts", 0)) >= max_age
    if stale and not _refreshing.is_set():
        _refreshing.set()

        def run():
            try:
                get(force=True)
            finally:
                _refreshing.clear()

        threading.Thread(target=run, daemon=True, name="omniroute-quota-refresh").start()
    return snap


# --------------------------------------------------------------------------- presentation

def low_windows(snap: dict, threshold: Optional[float] = None) -> list[dict]:
    th = snap.get("warn_percent", 10) if threshold is None else threshold
    low = []
    for p in snap.get("providers") or []:
        for w in p.get("windows") or []:
            if w["remaining_pct"] <= th:
                low.append({"provider": p["provider"], "account": p["label"], "window": w["name"],
                            "remaining_pct": w["remaining_pct"], "reset_at": w.get("reset_at")})
    for lim in snap.get("key_limits") or []:
        if lim["remaining_pct"] <= th or lim.get("exceeded"):
            low.append({"provider": "api-key limit", "account": (snap.get("key") or {}).get("name"),
                        "window": lim["name"], "remaining_pct": lim["remaining_pct"],
                        "reset_at": lim.get("reset_at")})
    return sorted(low, key=lambda x: x["remaining_pct"])


def _reset_in(iso: Optional[str]) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        secs = int((dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return ""
    if secs <= 0:
        return "resetting now"
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return "resets in " + (f"{d}d {h}h" if d else f"{h}h {m}m" if h else f"{m}m")


def warning_lines(snap: dict, threshold: Optional[float] = None) -> list[str]:
    lines = []
    for x in low_windows(snap, threshold):
        who = x["provider"] if x["account"] in (None, "", x["provider"]) else f"{x['provider']} ({x['account']})"
        tail = _reset_in(x.get("reset_at"))
        lines.append(f"{who} — {x['window']}: {x['remaining_pct']:.0f}% left" + (f", {tail}" if tail else ""))
    return lines


def render_text(snap: dict) -> str:
    out = [f"OmniRoute quota — {snap.get('base_url')} (fetched {snap.get('fetched_at')})"]
    provs = snap.get("providers") or []
    if provs:
        for p in provs:
            head = p["provider"] + (f" · {p['label']}" if p["label"] != p["provider"] else "")
            head += f" [{p['plan']}]" if p.get("plan") else ""
            if not p["windows"]:
                out.append(f"  {head}: unavailable ({p.get('reason') or 'no data'})")
                continue
            parts = []
            for w in p["windows"]:
                tail = _reset_in(w.get("reset_at"))
                parts.append(f"{w['name']} {w['remaining_pct']:.0f}% left" + (f" ({tail})" if tail else ""))
            out.append(f"  {head}: " + "; ".join(parts) + (" [stale]" if p.get("stale") else ""))
    key = snap.get("key")
    if key:
        cost = key.get("cost") or {}
        line = f"  API key '{key.get('name')}': ${(cost.get('usedUsd') or 0):.2f} this month"
        if cost.get("limitUsd"):
            line += f" of ${cost['limitUsd']:.2f}"
        out.append(line)
    for lim in snap.get("key_limits") or []:
        out.append(f"  key limit {lim['name']}: {lim['remaining_pct']:.0f}% left")
    for prob in snap.get("problems") or []:
        out.append(f"  ! {prob}")
    warn = warning_lines(snap)
    if warn:
        out.append(f"⚠ Below {snap.get('warn_percent')}%: " + " | ".join(warn))
    return "\n".join(out)


def public(snap: dict) -> dict:
    """Snapshot without internal fields, for tool/HTTP output."""
    d = {k: v for k, v in snap.items() if not k.startswith("_")}
    d["low"] = low_windows(snap)
    return d

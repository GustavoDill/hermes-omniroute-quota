"""OmniRoute Quota — agent half: omniroute_quota tool, /omniroute-quota command, low-quota warn hook."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from . import omniroute_quota_core as core

logger = logging.getLogger(__name__)

_SKILL_DIR = Path(__file__).parent / "skills" / "omniroute-quota-check"

TOOL_SCHEMA = {
    "name": "omniroute_quota",
    "description": (
        "Read remaining quota for every upstream provider account routed through OmniRoute "
        "(Claude, Codex, Gemini, Copilot, ...): each window's % remaining and reset time, plus this "
        "API key's spend and limits. Use before long tasks, when the user asks about quota/limits, "
        "or after 429/rate-limit errors. Returns JSON with providers[], key_limits[], low[] (windows "
        "at or below the warn threshold) and problems[]."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "refresh": {"type": "boolean",
                        "description": "Bypass the 3-minute cache and query OmniRoute now."},
            "provider": {"type": "string",
                         "description": "Optional provider id filter, e.g. 'claude' or 'codex'."},
            "threshold": {"type": "number",
                          "description": "Override the warn threshold (percent remaining) for low[]."},
        },
        "required": [],
    },
}


def _tool(args: dict[str, Any], **_kw) -> str:
    try:
        snap = core.get(force=bool(args.get("refresh")))
        data = core.public(snap)
        th = args.get("threshold")
        if th is not None:
            data["low"] = core.low_windows(snap, float(th))
            data["warn_percent"] = float(th)
        prov = str(args.get("provider") or "").strip().lower()
        if prov:
            data["providers"] = [p for p in data["providers"]
                                 if prov in p["provider"].lower() or prov in str(p["label"]).lower()]
            data["low"] = [x for x in data["low"] if prov in x["provider"].lower()]
        data["summary"] = core.render_text({**snap, "providers": data["providers"]})
        return json.dumps(data, default=str)
    except Exception as e:  # never raise into the agent loop
        return json.dumps({"error": f"omniroute_quota failed: {type(e).__name__}: {e}"})


def _command(raw_args: str = "", **_kw) -> str:
    arg = (raw_args or "").strip().lower()
    if arg == "doctor":
        return core.render_doctor(core.doctor())
    snap = core.get(force=arg in ("refresh", "-r", "--refresh"))
    if arg in ("json",):
        return json.dumps(core.public(snap), indent=2, default=str)
    return core.render_text(snap)


# Last warning text injected per session, so a steady low state is said once, not every turn.
_last_warned: dict[str, str] = {}


def _warn_hook(session_id: str = "", **_kw) -> Any:
    try:
        s = core.settings()
        if not s["auto_warn"]:
            return None
        snap = core.get_nonblocking()
        if not snap:
            return None
        lines = core.warning_lines(snap, s["warn_percent"])
        if not lines:
            _last_warned.pop(session_id, None)
            return None
        text = "\n".join(lines)
        if _last_warned.get(session_id) == text:
            return None
        _last_warned[session_id] = text
        if len(_last_warned) > 500:
            _last_warned.clear()
        return {"context": (
            f"[OmniRoute quota alert — at or below {s['warn_percent']}% remaining]\n"
            + "\n".join(f"- {ln}" for ln in lines)
            + "\nBriefly tell the user, e.g. \"Your quota is below "
            f"{s['warn_percent']}% for <provider> in OmniRoute\", before continuing. "
            "Before any long task, ask whether to proceed, split it, or switch model. "
            "Call omniroute_quota for details."
        )}
    except Exception as e:
        logger.debug("omniroute-quota warn hook failed: %s", e)
        return None


def _cli_setup(sub) -> None:
    subs = sub.add_subparsers(dest="orq_cmd")
    st = subs.add_parser("status", help="Show quota (default)")
    st.add_argument("--refresh", action="store_true")
    st.add_argument("--json", action="store_true")
    subs.add_parser("doctor", help="Detect this instance's OmniRoute URL/keys and test them")
    se = subs.add_parser("setup", help="Run doctor and pin the working URL + key env into plugin settings")
    se.add_argument("--yes", "-y", action="store_true", help="apply without asking")
    sub.set_defaults(func=_cli_run)


def _cli_run(args) -> int:
    cmd = getattr(args, "orq_cmd", None) or "status"
    if cmd == "doctor":
        r = core.doctor()
        print(core.render_doctor(r))
        return 0 if r.get("recommended") else 1
    if cmd == "setup":
        r = core.doctor()
        print(core.render_doctor(r))
        if not r.get("recommended"):
            return 1
        if not args.yes:
            try:
                if input("Pin the recommended settings? [Y/n] ").strip().lower() not in ("", "y", "yes"):
                    return 0
            except EOFError:
                print("No TTY; re-run with --yes to apply.")
                return 1
        for m in core.apply_recommended(r):
            print(m)
        return 0
    snap = core.get(force=bool(getattr(args, "refresh", False)))
    print(json.dumps(core.public(snap), indent=2, default=str) if getattr(args, "json", False)
          else core.render_text(snap))
    return 0 if snap.get("source") else 1


def register(ctx) -> None:
    ctx.register_tool(name="omniroute_quota", toolset="omniroute_quota", schema=TOOL_SCHEMA,
                      handler=_tool, emoji="📊")
    try:
        ctx.register_command("omniroute-quota", _command,
                             description="OmniRoute provider quota (args: refresh | json | doctor)",
                             args_hint="[refresh|json|doctor]")
    except Exception as e:
        logger.debug("omniroute-quota command not registered: %s", e)
    try:
        ctx.register_cli_command(name="omniroute-quota", help="OmniRoute provider quota (status/doctor/setup)",
                                 setup_fn=_cli_setup, handler_fn=_cli_run,
                                 description="Show OmniRoute quota, or detect and pin this instance's "
                                             "OmniRoute URL and key (doctor / setup).")
    except Exception as e:
        logger.debug("omniroute-quota CLI not registered: %s", e)
    ctx.register_hook("pre_llm_call", _warn_hook)
    skill_md = _SKILL_DIR / "SKILL.md"
    if hasattr(ctx, "register_skill") and skill_md.is_file():
        try:
            ctx.register_skill("omniroute-quota-check", skill_md,
                               description="OmniRoute quota: check, warn below threshold, ask.")
        except Exception as e:
            logger.debug("omniroute-quota skill not registered: %s", e)

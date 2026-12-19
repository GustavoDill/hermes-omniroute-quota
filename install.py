#!/usr/bin/env python3
"""Cross-platform installer for the omniroute-quota Hermes plugin (Windows, macOS, Linux).

Usage:  python install.py [--force] [--profile NAME] [--home PATH] [--no-enable]
  Windows:  py install.py      (or: python install.py)
  macOS/Linux:  python3 install.py

Finds the Hermes home the same way Hermes does: --home, else `hermes [-p NAME] config path`,
else $HERMES_HOME, else the platform default (%LOCALAPPDATA%\\hermes on Windows, ~/.hermes elsewhere).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

NAME = "omniroute-quota"
SRC = Path(__file__).resolve().parent
KEY_RE = re.compile(r"^(OMNIROUTE_API_KEY|OMNIROUTE_TOKEN|HERMES_CUSTOM_OMNIROUTE[A-Z0-9_]*_API_KEY)=\S")


def hermes_cmd() -> list[str] | None:
    exe = shutil.which("hermes") or shutil.which("hermes.exe") or shutil.which("hermes.cmd")
    return [exe] if exe else None


def run_hermes(args: list[str], profile: str | None, home: Path | None = None) -> subprocess.CompletedProcess | None:
    cmd = hermes_cmd()
    if not cmd:
        return None
    env = dict(os.environ)
    if home is not None:  # target exactly this home (explicit --home or an already-resolved profile dir)
        env["HERMES_HOME"] = str(home)
        profile = None
    full = cmd + (["-p", profile] if profile else []) + args
    try:
        return subprocess.run(full, capture_output=True, text=True, timeout=120, env=env)
    except Exception:
        return None


def platform_default() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"


def resolve_home(args) -> Path:
    if args.home:
        return Path(os.path.expandvars(os.path.expanduser(args.home)))
    res = run_hermes(["config", "path"], args.profile)
    if res and res.returncode == 0:
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if lines and lines[-1].lower().endswith(".yaml"):
            return Path(lines[-1]).parent
    if res and res.returncode != 0 and args.profile:
        sys.exit(f"hermes could not resolve profile {args.profile!r}: {(res.stderr or res.stdout).strip()}")
    env = os.environ.get("HERMES_HOME", "").strip()
    home = Path(env) if env else platform_default()
    return home / "profiles" / args.profile if args.profile else home


def main() -> int:
    ap = argparse.ArgumentParser(description=f"Install the {NAME} Hermes plugin")
    ap.add_argument("--force", "-f", action="store_true", help="replace an existing install")
    ap.add_argument("--profile", "-p", help="Hermes profile name")
    ap.add_argument("--home", help="explicit Hermes home directory")
    ap.add_argument("--no-enable", action="store_true", help="copy only, don't enable")
    ap.add_argument("--no-doctor", action="store_true", help="skip the detection report")
    args = ap.parse_args()

    home = resolve_home(args)
    if not home.is_dir():
        print(f"Hermes home not found: {home}\nPass --home <path> or set HERMES_HOME.", file=sys.stderr)
        return 1
    dest = home / "plugins" / NAME
    print(f"Hermes home: {home}")

    if dest.resolve() != SRC:
        if dest.exists():
            if not args.force:
                print(f"{dest} exists; re-run with --force to replace it", file=sys.stderr)
                return 1
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(SRC, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    print(f"Copied to {dest}")

    if not args.no_enable:
        res = run_hermes(["plugins", "enable", NAME], args.profile, home)
        if res is None:
            print(f"hermes CLI not on PATH; run: hermes plugins enable {NAME}")
        else:
            out = (res.stdout + res.stderr).strip().splitlines()
            print(out[0] if out else f"hermes plugins enable exited {res.returncode}")
            if res.returncode != 0:
                print(f"Enable manually: hermes plugins enable {NAME}")

    env_path = home / ".env"
    try:
        text = env_path.read_text(encoding="utf-8-sig")
    except Exception:
        text = ""
    if not any(KEY_RE.match(ln.strip()) for ln in text.splitlines()):
        print(f"\nNo standard OmniRoute key variable in {env_path}. If doctor below finds none either,")
        print("add:  OMNIROUTE_API_KEY=<your OmniRoute key with the self:account-quota scope>")

    if not args.no_doctor:
        print("\n--- doctor: detecting this instance's OmniRoute URL and key ---")
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import omniroute_quota_core as c; "
                "print(c.render_doctor(c.doctor()))")
        env = dict(os.environ, HERMES_HOME=str(home))
        res = run_hermes(["omniroute-quota", "doctor"], None, home)  # Hermes' own Python reads config.yaml
        if res is not None and "Probes:" in (res.stdout or ""):
            print(res.stdout.rstrip())
        else:
            try:
                subprocess.run([sys.executable, "-c", code, str(dest)], env=env, timeout=90, check=False)
            except Exception as e:
                print(f"doctor could not run here ({type(e).__name__}); later run: hermes omniroute-quota doctor")
        print("\nIf a 'Recommended' line appears, pin it with:  hermes omniroute-quota setup --yes")

    print("\nNext: restart the Hermes gateway once (hermes gateway restart), then in Desktop/Webapp")
    print("turn on 'OmniRoute Quota' under Capabilities > Plugins. See AGENTS.md for every case.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

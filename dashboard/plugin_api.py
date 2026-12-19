"""OmniRoute Quota backend, mounted at /api/plugins/omniroute-quota/.

GET /quota?refresh=0|1  -> normalized snapshot (no secrets)
GET /health             -> mount probe
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from fastapi import APIRouter, Query
from starlette.concurrency import run_in_threadpool

router = APIRouter()

_CORE_NAME = "omniroute_quota_core_dashboard"


def _core():
    mod = sys.modules.get(_CORE_NAME)
    if mod is None:
        path = Path(__file__).resolve().parent.parent / "omniroute_quota_core.py"
        spec = importlib.util.spec_from_file_location(_CORE_NAME, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[_CORE_NAME] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


@router.get("/health")
async def health():
    return {"ok": True}


@router.get("/quota")
async def quota(refresh: int = Query(0)):
    core = _core()
    snap = await run_in_threadpool(core.get, core.CACHE_TTL, bool(refresh))
    return core.public(snap)

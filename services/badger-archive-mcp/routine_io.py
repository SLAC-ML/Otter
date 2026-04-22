"""
Routine draft save — validates via Badger's Pydantic model when
available, writes to the sandbox dir under _agent_data/proposed_routines/.

If Badger (and its heavy torch/xopt stack) isn't installed in the venv,
we fall back to a raw YAML dump with a shape-only sanity check. Output
is still operator-reviewable — validation is nice-to-have, not critical.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

# Try the full Badger path (requires BADGER_PLUGIN_ROOT + torch + xopt).
# Fall back to None if any of that isn't available.
_Routine: Any | None = None
try:
    import badger_init  # noqa: F401  — sets Badger settings singleton
    from badger.routine import Routine as _Routine
    logger.info("routine_io: Badger Routine validator available")
except Exception as exc:
    logger.info("routine_io: Badger unavailable (%s); using raw-YAML fallback", exc)

OTTER_ROOT = os.environ.get("OTTER_ROOT", ".")
PROPOSED_DIR = Path(OTTER_ROOT) / "_agent_data" / "proposed_routines"
PROPOSED_DIR.mkdir(parents=True, exist_ok=True)

REQUIRED_TOP_LEVEL = {"name", "environment", "generator", "vocs"}


def _default_filename(routine_dict: dict[str, Any]) -> str:
    env_name = (routine_dict.get("environment") or {}).get("name", "routine")
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    return f"{env_name}-{ts}.yaml"


def _shape_check(routine_dict: dict[str, Any]) -> str | None:
    """Minimal schema sanity check when Badger isn't available.
    Returns an error string, or None if shape looks OK."""
    missing = REQUIRED_TOP_LEVEL - set(routine_dict.keys())
    if missing:
        return f"Missing required top-level keys: {sorted(missing)}"
    vocs = routine_dict.get("vocs") or {}
    if not isinstance(vocs, dict):
        return "vocs must be a mapping"
    if "variables" not in vocs or "objectives" not in vocs:
        return "vocs must contain at least 'variables' and 'objectives'"
    return None


def save_routine_draft(
    routine_dict: dict[str, Any],
    filename: str | None = None,
) -> dict[str, Any]:
    """
    Save a proposed routine to the sandbox directory. Validates via
    Badger's Pydantic model when available, otherwise shape-checks
    and dumps raw YAML.

    Returns { ok: True, path, bytes, validated: bool } on success or
            { ok: False, error: str }.
    """
    # Filename sanitation
    if filename is None:
        filename = _default_filename(routine_dict)
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"ok": False, "error": "filename must be a plain basename (no path)"}
    if not filename.endswith((".yaml", ".yml")):
        filename = f"{filename}.yaml"

    validated = False
    serialized: dict[str, Any] = routine_dict

    if _Routine is not None:
        try:
            routine = _Routine.model_validate(routine_dict)
            serialized = routine.model_dump(exclude_none=True)
            validated = True
        except Exception as exc:
            return {"ok": False, "error": f"Routine validation failed: {exc}"}
    else:
        err = _shape_check(routine_dict)
        if err:
            return {"ok": False, "error": f"Routine shape check failed: {err}"}

    dest = PROPOSED_DIR / filename
    dest.write_text(yaml.safe_dump(serialized, default_flow_style=False, sort_keys=False))
    return {
        "ok": True,
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "validated": validated,
    }

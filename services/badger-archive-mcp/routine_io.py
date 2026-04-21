"""
Routine draft save — validates via Badger's Pydantic model, writes
to the sandbox dir under _agent_data/proposed_routines/.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

# badger_init must run BEFORE importing badger.routine
import badger_init  # noqa: F401
from badger.routine import Routine

OTTER_ROOT = os.environ.get("OTTER_ROOT", ".")
PROPOSED_DIR = Path(OTTER_ROOT) / "_agent_data" / "proposed_routines"
PROPOSED_DIR.mkdir(parents=True, exist_ok=True)


def _default_filename(routine_dict: dict[str, Any]) -> str:
    env_name = (routine_dict.get("environment") or {}).get("name", "routine")
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    return f"{env_name}-{ts}.yaml"


def save_routine_draft(
    routine_dict: dict[str, Any],
    filename: str | None = None,
) -> dict[str, Any]:
    """
    Validate a routine dict via Badger's Pydantic model, serialize, and
    save to the sandbox directory.

    Returns { ok: bool, path: str, bytes: int } on success or
            { ok: False, error: str } on validation failure.
    """
    # Filename sanitation
    if filename is None:
        filename = _default_filename(routine_dict)
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"ok": False, "error": "filename must be a plain basename (no path)"}
    if not filename.endswith((".yaml", ".yml")):
        filename = f"{filename}.yaml"

    # Validate via Badger's Pydantic model
    try:
        routine = Routine.model_validate(routine_dict)
    except Exception as exc:
        # Surface the validation error verbatim — don't paper over it
        return {"ok": False, "error": f"Routine validation failed: {exc}"}

    # Serialize
    try:
        serialized = routine.model_dump(exclude_none=True)
    except Exception:
        serialized = routine_dict  # fallback to input dict

    dest = PROPOSED_DIR / filename
    dest.write_text(yaml.safe_dump(serialized, default_flow_style=False, sort_keys=False))
    return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size}

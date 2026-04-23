"""
Routine draft save — validates via Badger's Pydantic model when
available, writes to the sandbox dir under _agent_data/proposed_routines/.

If Badger (and its heavy torch/xopt stack) isn't installed in the venv,
we fall back to a raw YAML dump with a shape-only sanity check. Output
is still operator-reviewable — validation is nice-to-have, not critical.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from env_loader import find_facility_config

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


def _flatten_nested_params(d: dict[str, Any], keys: list[str]) -> tuple[dict, list[str]]:
    """
    Common LLM mistake: putting xopt Generator fields inside a nested
    `params` dict (mirroring `environment.params`). xopt Generators
    take their fields at the top level and reject `params` as extra.

    For each key in `keys`, if d[key] is a dict with a nested `params`
    dict, lift those params up into d[key]. Returns (fixed_dict, notes).
    """
    fixed = dict(d)
    notes: list[str] = []
    for key in keys:
        sub = fixed.get(key)
        if not isinstance(sub, dict):
            continue
        params = sub.get("params")
        if not isinstance(params, dict):
            continue
        new_sub = {k: v for k, v in sub.items() if k != "params"}
        for k, v in params.items():
            if k not in new_sub:
                new_sub[k] = v
        fixed[key] = new_sub
        notes.append(f"flattened {key}.params into {key} (removed 1 level of nesting)")
    return fixed, notes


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
    routine_dict: dict[str, Any] | str,
    filename: str | None = None,
) -> dict[str, Any]:
    """
    Save a proposed routine to the sandbox directory. Validates via
    Badger's Pydantic model when available, otherwise shape-checks
    and dumps raw YAML.

    Returns { ok: True, path, bytes, validated: bool } on success or
            { ok: False, error: str }.
    """
    # Some MCP clients JSON-encode nested-object parameters as strings
    # when crossing the transport. Accept either shape.
    if isinstance(routine_dict, str):
        try:
            routine_dict = json.loads(routine_dict)
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "error": f"routine_dict arrived as a string and failed to parse as JSON: {exc}",
            }
    if not isinstance(routine_dict, dict):
        return {
            "ok": False,
            "error": f"routine_dict must be a mapping, got {type(routine_dict).__name__}",
        }

    # Filename sanitation
    if filename is None:
        filename = _default_filename(routine_dict)
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"ok": False, "error": "filename must be a plain basename (no path)"}
    if not filename.endswith((".yaml", ".yml")):
        filename = f"{filename}.yaml"

    dest = PROPOSED_DIR / filename
    validated = False
    auto_fixes: list[str] = []
    facility_used: str | None = None

    # Detect facility from env name; if the routine's env lives in a
    # different facility than our MCP server's BADGER_PLUGIN_ROOT,
    # subprocess-validate with that facility's config.yaml so Badger's
    # factory can find the env plugin.
    env_name = (routine_dict.get("environment") or {}).get("name")
    facility_info = find_facility_config(env_name) if env_name else None

    if facility_info is not None and _Routine is not None:
        facility_name, _ = facility_info
        # Common auto-fix before shipping to the subprocess (leniency
        # parity with the in-process path).
        payload_dict, notes = _flatten_nested_params(routine_dict, ["generator"])
        auto_fixes.extend(notes)

        helper = Path(__file__).parent / "validate_and_dump.py"
        try:
            proc = subprocess.run(
                [sys.executable, str(helper), facility_name, str(dest)],
                input=json.dumps(payload_dict),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except Exception as exc:
            return {"ok": False, "error": f"subprocess validator failed to launch: {exc}"}

        if proc.returncode == 0:
            return {
                "ok": True,
                "path": str(dest),
                "bytes": dest.stat().st_size,
                "validated": True,
                "facility": facility_name,
                **({"auto_fixes": auto_fixes} if auto_fixes else {}),
            }
        return {
            "ok": False,
            "error": (
                f"Routine validation failed (facility={facility_name}): "
                f"{proc.stderr.strip() or proc.stdout.strip()}"
            ),
        }

    if _Routine is not None:
        routine = None
        first_exc: Exception | None = None
        # Badger's Routine model_validator(mode="before") mutates the input
        # dict (pops `name` while instantiating the generator/env). Always
        # deep-copy before each validate call so retries see a fresh dict.
        try:
            routine = _Routine.model_validate(copy.deepcopy(routine_dict))
        except Exception as exc:
            first_exc = exc
            # Try common auto-fixes (e.g. generator.params → generator.*)
            fixed, notes = _flatten_nested_params(routine_dict, ["generator"])
            if fixed != routine_dict:
                try:
                    routine = _Routine.model_validate(copy.deepcopy(fixed))
                    routine_dict = fixed
                    auto_fixes.extend(notes)
                except Exception:
                    pass
        if routine is None:
            hint = (
                " — hint: xopt Generators take their config fields at the "
                "top level of `generator`, NOT under `generator.params`. "
                "Example: `generator: {name: expected_improvement, "
                "n_candidates: 1, n_monte_carlo_samples: 128}`."
            )
            return {
                "ok": False,
                "error": f"Routine validation failed: {first_exc}{hint}",
            }
        try:
            # xopt's .dump() (inherited) handles torch tensors, DataFrames,
            # custom Pydantic serializers — the full Badger-compatible path.
            routine.dump(str(dest))
            validated = True
        except Exception as exc:
            logger.warning("routine.dump() failed (%s); falling back to raw yaml", exc)
            dest.write_text(
                yaml.safe_dump(routine_dict, default_flow_style=False, sort_keys=False)
            )
    else:
        err = _shape_check(routine_dict)
        if err:
            return {"ok": False, "error": f"Routine shape check failed: {err}"}
        dest.write_text(
            yaml.safe_dump(routine_dict, default_flow_style=False, sort_keys=False)
        )

    result = {
        "ok": True,
        "path": str(dest),
        "bytes": dest.stat().st_size,
        "validated": validated,
    }
    if auto_fixes:
        result["auto_fixes"] = auto_fixes
    return result

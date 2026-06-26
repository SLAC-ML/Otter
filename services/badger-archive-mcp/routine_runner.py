"""
Spawn `badger run <yaml>` as a disowned subprocess.

Sandbox policy:
  Only routine files under either of these trees are runnable:
    - ${OTTER_ROOT}/_agent_data/proposed_routines/
    - ${BADGER_ARCHIVE_ROOT}/                       (re-run past routines)
  Anything else is rejected — we never let the agent run an arbitrary file.

Subprocess details:
  - Uses the venv's `badger` entry point (resolved absolute).
  - Inherits DISPLAY (so Qt GUI can pop up on the user's X server),
    HTTPS_PROXY, etc. from the parent shell that launched Claude Code.
  - stdout/stderr go to ${OTTER_ROOT}/_agent_data/runs/<name>-<ts>.log
  - Process is detached via `start_new_session=True`; killing the
    MCP server doesn't kill the optimization.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from env_loader import find_facility_config

OTTER_ROOT = Path(os.environ.get("OTTER_ROOT", ".")).resolve()
PROPOSED_DIR = (OTTER_ROOT / "_agent_data" / "proposed_routines").resolve()
RUNS_LOG_DIR = (OTTER_ROOT / "_agent_data" / "runs").resolve()
RUNS_LOG_DIR.mkdir(parents=True, exist_ok=True)

ARCHIVE_ROOT = Path(
    os.environ.get("BADGER_ARCHIVE_ROOT", "/sdf/group/mli/zhezhang/AgenticOpt/badger-archive")
).resolve()


def _is_under(child: Path, parent: Path) -> bool:
    """True iff child resolves to a path under parent (both resolved)."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _sandbox_check(routine_path: Path) -> str | None:
    """Return an error string, or None if path is allowed."""
    if not routine_path.is_file():
        return f"not a file: {routine_path}"
    if not (routine_path.suffix in (".yaml", ".yml")):
        return f"not a YAML file: {routine_path.name}"
    if _is_under(routine_path, PROPOSED_DIR):
        return None
    if _is_under(routine_path, ARCHIVE_ROOT):
        return None
    return (
        f"path not in allowed sandboxes: must be under "
        f"{PROPOSED_DIR} or {ARCHIVE_ROOT}"
    )


def run_routine(
    routine_path: str,
    headless: bool = False,
    auto_run: bool = True,
) -> dict[str, Any]:
    """
    Launch `badger run <routine_path>` as a disowned subprocess.

    Args:
        routine_path: absolute or OTTER_ROOT-relative path to routine YAML.
        headless: if True, pass --headless (no GUI; stdout/stderr capture
            the evaluation stream). If False (default), launch the Badger
            Qt GUI — requires DISPLAY to be set in the parent environment.
        auto_run: if True (default), pass --auto-run so optimization
            starts immediately instead of prompting "Press Y to start".

    Returns on success:
        { ok: True, pid, log_path, command, mode }
    On sandbox rejection or missing tool:
        { ok: False, error: str }
    """
    path = Path(routine_path)
    if not path.is_absolute():
        path = (OTTER_ROOT / path).resolve()

    err = _sandbox_check(path)
    if err:
        return {"ok": False, "error": err}

    # OTTER_BADGER_BIN lets a deployment pin the exact badger launcher
    # (the workshop uses a HOME-redirecting shim) regardless of PATH
    # ordering — venv activation re-prepends the real entry point.
    badger_bin = os.environ.get("OTTER_BADGER_BIN") or shutil.which("badger")
    if not badger_bin:
        return {"ok": False, "error": "badger CLI not found on PATH"}
    if not (os.path.isfile(badger_bin) and os.access(badger_bin, os.X_OK)):
        return {"ok": False, "error": f"badger launcher not executable: {badger_bin}"}

    # Load the env name from the routine YAML to pick the right
    # facility config (each facility has its own plugin root).
    facility_used: str | None = None
    facility_cfg: str | None = None
    try:
        with open(path) as f:
            routine_data = yaml.safe_load(f) or {}
        env_name = (routine_data.get("environment") or {}).get("name")
        if env_name:
            info = find_facility_config(env_name)
            if info is not None:
                facility_used, facility_cfg = info
    except Exception:
        pass  # best-effort; badger will error out if env isn't findable

    mode = "headless" if headless else "gui"
    cmd = [badger_bin]
    if facility_cfg:
        # -cf must come BEFORE the subcommand (global flag)
        cmd.extend(["-cf", facility_cfg])
    cmd.extend(["run", str(path)])
    if headless:
        cmd.append("--headless")
    if auto_run:
        cmd.append("--auto-run")

    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    log_path = RUNS_LOG_DIR / f"{path.stem}-{mode}-{ts}.log"
    log_fp = open(log_path, "wb")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=os.environ.copy(),
        )
    except Exception as exc:
        log_fp.close()
        return {"ok": False, "error": f"failed to spawn badger: {exc}"}

    return {
        "ok": True,
        "pid": proc.pid,
        "log_path": str(log_path),
        "command": cmd,
        "mode": mode,
        "facility": facility_used,
    }

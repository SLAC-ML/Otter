"""
FACET autonomous-tuning campaign workspace.

A campaign owns one long-lived `env_worker` subprocess that holds a
single Badger Environment (`inj_emit`) alive across all stages. Each
stage talks to the worker via a JSON-line FIFO and watches for a
`done.flag` sentinel + a per-stage `result.json`.

Disk layout (everything under ${OTTER_ROOT}/_agent_data/auto_facet/<campaign_id>/):

    meta.json              campaign config + status
    handle.json            { pid, started_at, fifo_path, ... }
    worker.log             env_worker stderr (logging)
    cmd.fifo               MCP → worker command pipe (one JSON per line)
    stages/
        01_laser_steering/
            command.json   command sent
            live.jsonl     per-evaluation tee (mirrors Badger's pattern)
            dump.yaml      Xopt-produced dump
            result.json    {ok, best_inputs, best_metric, elapsed_s, ...}
            done.flag      sentinel — worker writes this when stage finishes
        02_schottky/
        ...

State is all on disk so the MCP server can be restarted without losing
track of an in-flight stage.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

OTTER_ROOT = Path(os.environ.get("OTTER_ROOT", ".")).resolve()
CAMPAIGNS_ROOT = (OTTER_ROOT / "_agent_data" / "auto_facet").resolve()
CAMPAIGNS_ROOT.mkdir(parents=True, exist_ok=True)


# ── Paths ─────────────────────────────────────────────────────────────


def campaign_dir(campaign_id: str) -> Path:
    return CAMPAIGNS_ROOT / campaign_id


def stage_dir(campaign_id: str, stage_index: int, stage_name: str) -> Path:
    return campaign_dir(campaign_id) / "stages" / f"{stage_index:02d}_{stage_name}"


# ── Lifecycle ─────────────────────────────────────────────────────────


def start_campaign(
    name: str,
    target_objectives: dict[str, float] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """
    Initialize a campaign workspace and spawn its env_worker subprocess.
    Returns {ok, campaign_id, pid, ...}.

    The worker is started with the FACET venv's Python (FACET_VENV_PY)
    and inherits BADGER_RESOURCES + PYTHONPATH from the parent
    process — set those in launch_acr.sh before starting Otter.
    """
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:40]
    campaign_id = f"{safe}-{ts}"
    d = campaign_dir(campaign_id)
    d.mkdir(parents=True, exist_ok=False)
    (d / "stages").mkdir()

    meta = {
        "campaign_id": campaign_id,
        "name": name,
        "target_objectives": target_objectives or {},
        "notes": notes,
        "started_at": ts,
        "stages_run": [],
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=2))

    fifo = d / "cmd.fifo"
    if not fifo.exists():
        os.mkfifo(str(fifo), mode=0o600)

    # Resolve worker entrypoint + venv python from environment
    here = Path(__file__).resolve().parent
    worker_py = here / "env_worker.py"
    facet_py = os.environ.get("FACET_VENV_PY")
    if not facet_py or not Path(facet_py).is_file():
        return {
            "ok": False,
            "error": (
                "FACET_VENV_PY not set or not executable. Export it in "
                "launch_acr.sh: FACET_VENV_PY=<AgenticOpt>/.venv/bin/python"
            ),
        }

    log_path = d / "worker.log"
    log_fp = open(log_path, "wb")

    # The stage routines come from the editable `autonomous_control` package, and
    # env_worker bootstraps the inj_emit Environment's sys.path itself (via
    # BADGER_RESOURCES) — so NO AgenticOpt prepend is needed. It previously let a
    # stray `import facet.*` resolve to the retired AgenticOpt/facet copy; dropping
    # it means a stale on-ACR copy can never be picked up.
    env = os.environ.copy()
    env["FACET_CAMPAIGN_DIR"] = str(d)
    env["FACET_CAMPAIGN_ID"] = campaign_id

    try:
        proc = subprocess.Popen(
            [facet_py, str(worker_py)],
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=env,
        )
    except Exception as exc:
        log_fp.close()
        return {"ok": False, "error": f"failed to spawn env_worker: {exc}"}

    handle = {
        "campaign_id": campaign_id,
        "pid": proc.pid,
        "started_at": datetime.now().isoformat(),
        "fifo_path": str(fifo),
        "worker_log": str(log_path),
        "python": facet_py,
    }
    (d / "handle.json").write_text(json.dumps(handle, indent=2))

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "pid": proc.pid,
        "campaign_dir": str(d),
        "fifo_path": str(fifo),
        "worker_log": str(log_path),
    }


def stop_campaign(campaign_id: str) -> dict[str, Any]:
    """SIGTERM the env_worker. Use at end-of-campaign or to abandon."""
    d = campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}
    handle = _read_handle(campaign_id)
    if not handle:
        return {"ok": False, "error": "no handle"}
    pid = handle.get("pid")
    if not pid:
        return {"ok": False, "error": "handle missing pid"}
    if not pid_alive(pid):
        return {"ok": True, "status": "already_gone", "pid": pid}
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception as exc:
        return {"ok": False, "error": f"SIGTERM failed: {exc}"}
    return {"ok": True, "status": "sigterm_sent", "pid": pid}


def campaign_status(campaign_id: str) -> dict[str, Any]:
    d = campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}
    meta = _read_meta(campaign_id)
    handle = _read_handle(campaign_id) or {}
    alive = bool(handle.get("pid") and pid_alive(handle["pid"]))
    return {
        "ok": True,
        "campaign_id": campaign_id,
        "alive": alive,
        "pid": handle.get("pid"),
        "stages_run": meta.get("stages_run", []),
        "campaign_dir": str(d),
        "worker_log": handle.get("worker_log"),
    }


# ── Stage dispatch (write command, wait for done.flag) ────────────────


def send_stage_command(
    campaign_id: str,
    stage_name: str,
    params: dict[str, Any],
    timeout_s: float = 1800.0,
) -> dict[str, Any]:
    """
    Drop a JSON command on the worker's FIFO, then poll for the
    matching <stage>/done.flag. Read result.json when done. Stage
    indexes increment monotonically per campaign.
    """
    d = campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}
    handle = _read_handle(campaign_id)
    if not handle:
        return {"ok": False, "error": "no handle"}
    pid = handle.get("pid")
    if not pid or not pid_alive(pid):
        return {"ok": False, "error": f"env_worker pid {pid} not alive"}

    # Allocate a fresh stage slot (monotonic index)
    stage_index = _next_stage_index(campaign_id)
    sd = stage_dir(campaign_id, stage_index, stage_name)
    sd.mkdir(parents=True, exist_ok=False)

    cmd = {
        "stage_index": stage_index,
        "stage_name": stage_name,
        "stage_dir": str(sd),
        "params": params,
        "submitted_at": datetime.now().isoformat(),
    }
    (sd / "command.json").write_text(json.dumps(cmd, indent=2))

    # Append to meta.stages_run
    meta = _read_meta(campaign_id)
    meta.setdefault("stages_run", []).append({
        "index": stage_index,
        "name": stage_name,
        "stage_dir": str(sd),
        "submitted_at": cmd["submitted_at"],
    })
    _write_meta(campaign_id, meta)

    # Send the command — open(fifo, "a") blocks until the worker has a
    # reader open, but env_worker opens its end on startup so this is
    # immediate after the worker has finished bootstrapping.
    fifo = Path(handle["fifo_path"])
    try:
        with open(fifo, "a") as f:
            f.write(json.dumps(cmd) + "\n")
            f.flush()
    except Exception as exc:
        return {"ok": False, "error": f"fifo write failed: {exc}"}

    # Wait for done.flag
    done = sd / "done.flag"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if done.is_file():
            break
        if not pid_alive(pid):
            return {
                "ok": False,
                "error": "env_worker died while running stage",
                "stage_dir": str(sd),
                "worker_log": handle.get("worker_log"),
            }
        time.sleep(0.5)
    else:
        return {
            "ok": False,
            "error": f"stage timed out after {timeout_s} s",
            "stage_dir": str(sd),
        }

    # Read result.json
    result_path = sd / "result.json"
    if not result_path.is_file():
        return {
            "ok": False,
            "error": "done.flag without result.json — check worker.log",
            "stage_dir": str(sd),
        }
    try:
        result = json.loads(result_path.read_text())
    except Exception as exc:
        return {"ok": False, "error": f"failed to parse result.json: {exc}"}

    result["stage_dir"] = str(sd)
    result["stage_index"] = stage_index
    return result


def _next_stage_index(campaign_id: str) -> int:
    """First unused integer ≥ 1 in stages/."""
    stages_root = campaign_dir(campaign_id) / "stages"
    used = {
        int(p.name.split("_", 1)[0])
        for p in stages_root.iterdir()
        if p.is_dir() and p.name[:2].isdigit()
    }
    n = 1
    while n in used:
        n += 1
    return n


# ── Helpers ───────────────────────────────────────────────────────────


def _read_meta(campaign_id: str) -> dict[str, Any]:
    return json.loads((campaign_dir(campaign_id) / "meta.json").read_text())


def _write_meta(campaign_id: str, meta: dict[str, Any]) -> None:
    (campaign_dir(campaign_id) / "meta.json").write_text(
        json.dumps(meta, indent=2)
    )


def _read_handle(campaign_id: str) -> dict[str, Any] | None:
    p = campaign_dir(campaign_id) / "handle.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except Exception:
        return False

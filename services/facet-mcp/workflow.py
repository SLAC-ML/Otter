"""
Verified YAML-workflow lifecycle for facet-mcp (v2).

Spawns a workflow_worker (which owns one inj_emit Environment and runs the
verified engine over a YAML), then streams its per-step progress from disk.
Mirrors campaign.py's on-disk model so a poll/status can reconnect after an
MCP restart. Workspaces live under ${OTTER_ROOT}/_agent_data/auto_facet_wf/.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

OTTER_ROOT = Path(os.environ.get("OTTER_ROOT", ".")).resolve()
WF_ROOT = (OTTER_ROOT / "_agent_data" / "auto_facet_wf").resolve()
WF_ROOT.mkdir(parents=True, exist_ok=True)

HERE = Path(__file__).resolve().parent
CANNED_DIR = HERE / "workflows"          # canned YAML library shipped with facet-mcp


# ── helpers ───────────────────────────────────────────────────────────

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def _n_steps(wf) -> int:
    steps = wf.get("steps") if isinstance(wf, dict) else wf
    return len(steps or [])


def _load_workflow(workflow: Any):
    """Accept an inline dict/list, a YAML string, or a canned workflow name."""
    if isinstance(workflow, (dict, list)):
        return workflow
    if isinstance(workflow, str):
        canned = CANNED_DIR / f"{workflow}.yml"
        if canned.is_file():
            return yaml.safe_load(canned.read_text())
        try:
            parsed = yaml.safe_load(workflow)
            if isinstance(parsed, (dict, list)):
                return parsed
        except Exception:
            pass
    return None


def list_workflows() -> dict:
    canned = sorted(p.stem for p in CANNED_DIR.glob("*.yml")) if CANNED_DIR.is_dir() else []
    return {"ok": True, "canned": canned, "canned_dir": str(CANNED_DIR)}


# ── lifecycle ─────────────────────────────────────────────────────────

def start_workflow(workflow: Any, name: str = "") -> dict:
    wf = _load_workflow(workflow)
    if wf is None:
        return {"ok": False,
                "error": f"could not load workflow (unknown canned name or invalid YAML): {workflow!r}",
                "available": list_workflows()["canned"]}

    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (name or "wf"))[:40]
    wid = f"{safe}-{ts}"
    d = WF_ROOT / wid
    d.mkdir(parents=True, exist_ok=False)
    (d / "workflow.yaml").write_text(yaml.safe_dump(wf, sort_keys=False))

    facet_py = os.environ.get("FACET_VENV_PY")
    if not facet_py or not Path(facet_py).is_file():
        return {"ok": False,
                "error": "FACET_VENV_PY not set or not executable (export it in launch_acr.sh)"}

    env = os.environ.copy()
    env["FACET_WORKFLOW_DIR"] = str(d)

    log_fp = open(d / "worker.log", "wb")
    try:
        proc = subprocess.Popen(
            [facet_py, str(HERE / "workflow_worker.py")],
            stdout=log_fp, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, close_fds=True, env=env,
        )
    except Exception as exc:
        log_fp.close()
        return {"ok": False, "error": f"failed to spawn workflow_worker: {exc}"}

    (d / "handle.json").write_text(json.dumps({
        "workflow_id": wid, "pid": proc.pid,
        "started_at": datetime.now().isoformat(),
        "worker_log": str(d / "worker.log"), "python": facet_py,
    }, indent=2))

    return {
        "ok": True, "workflow_id": wid, "pid": proc.pid,
        "workflow_dir": str(d), "n_steps": _n_steps(wf),
        "worker_log": str(d / "worker.log"),
    }


def poll_workflow(workflow_id: str, since_line: int = 0) -> dict:
    d = WF_ROOT / workflow_id
    if not d.is_dir():
        return {"ok": False, "error": f"no such workflow: {workflow_id}"}
    rows = []
    live = d / "live.jsonl"
    if live.is_file():
        for i, ln in enumerate(live.read_text().splitlines()):
            if i >= since_line and ln.strip():
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    pass
    status = _read_json(d / "workflow.json")
    return {
        "ok": True, "workflow_id": workflow_id,
        "rows": rows, "next_line": since_line + len(rows),
        "current": status.get("current"), "steps": status.get("steps", []),
        "done": (d / "done.flag").is_file(),
    }


def workflow_status(workflow_id: str) -> dict:
    d = WF_ROOT / workflow_id
    if not d.is_dir():
        return {"ok": False, "error": f"no such workflow: {workflow_id}"}
    handle = _read_json(d / "handle.json")
    status = _read_json(d / "workflow.json")
    alive = bool(handle.get("pid") and _pid_alive(handle["pid"]))
    return {
        "ok": True, "workflow_id": workflow_id,
        "alive": alive, "done": (d / "done.flag").is_file(),
        "current": status.get("current"), "steps": status.get("steps", []),
        "worker_log": handle.get("worker_log"),
    }


def stop_workflow(workflow_id: str) -> dict:
    d = WF_ROOT / workflow_id
    if not d.is_dir():
        return {"ok": False, "error": f"no such workflow: {workflow_id}"}
    handle = _read_json(d / "handle.json")
    pid = handle.get("pid")
    if not pid:
        return {"ok": False, "error": "no handle/pid"}
    if not _pid_alive(pid):
        return {"ok": True, "status": "already_gone", "pid": pid}
    try:
        os.kill(pid, signal.SIGTERM)
    except Exception as exc:
        return {"ok": False, "error": f"SIGTERM failed: {exc}"}
    return {"ok": True, "status": "sigterm_sent", "pid": pid,
            "note": "worker halts after the current step; env is restored to the pre-workflow snapshot"}

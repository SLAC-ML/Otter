"""
Bridge to autonomous-control's UNIFIED ENTRANCE for the v2 auto-tune skill.

Design (per operator request): the skill *composes* an AGENT.md-style YAML from
the user's query (no canned files), then — for each phase — the skill drives:

    1. check_facet_state()   pre-check the machine
    2. (skill composes YAML)  the phase as an AGENT.md step list
    3. run_facet_yaml()      run it via the UNIFIED ENTRANCE
                             (`python -m autonomous_control.facet.runner`), so we
                             inherit its xopt logging + combined xopt dump
    4. verify_facet_yaml()   read that dump, extract the metric (feasible-best via
                             select_best), apply the existing stage verifier

Everything for a run lands in a caller-chosen `dump_location` (a subfolder under
the cwd, or any path the operator specifies) — the runner's log
(`automatic_workflow_*.log`), its combined dump (`automatic_workflow_xopt_*.yaml`),
and the composed `workflow.yaml`.

The `dump_location` IS the run handle: poll/verify/stop all take it.
"""

from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

# AGENT.md canonical type -> v1 stage name (to reach the right verifier)
_ALIAS = {
    "optimize_laser_steering":     "laser_steering",
    "optimize_schottky":           "schottky",
    "minimize_injector_emittance": "emittance_opt",
    "optimize_alignment":          "beam_steering",
    "tcav_phasing":                "tcav_phasing",
    "minimize_energy_spread":      "energy_spread",
}

# v2-orchestration keys that are NOT part of an AGENT.md runner step
_NON_RUNNER_KEYS = {"verify", "retry", "requires", "on_fail", "defaults", "phase", "label"}


# ── workflow normalization ────────────────────────────────────────────

def _normalize_workflow(workflow: Any) -> list[dict]:
    """Coerce whatever the skill passes into a bare AGENT.md step list with FLAT
    params (what the runner expects: `- type: X\\n  n_steps: 30`). Accepts a bare
    list, a {steps: [...]} dict, a single-step dict, or a YAML string; tolerates
    v2-style nested `params:` + orchestration keys (verify/retry/...) by flattening
    and dropping them."""
    if isinstance(workflow, str):
        workflow = yaml.safe_load(workflow)
    if isinstance(workflow, dict):
        steps = workflow.get("steps") if "steps" in workflow else [workflow]
    elif isinstance(workflow, list):
        steps = workflow
    else:
        raise ValueError(f"unsupported workflow type: {type(workflow).__name__}")

    out = []
    for raw in steps or []:
        step = {k: v for k, v in dict(raw).items() if k not in _NON_RUNNER_KEYS}
        params = step.pop("params", None)
        if isinstance(params, dict):
            step.update(params)
        out.append(step)
    return out


# ── run ───────────────────────────────────────────────────────────────

def _resolve_dump_location(dump_location: str | None, name: str) -> Path:
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (name or "run"))[:48]
    if dump_location:
        p = Path(dump_location)
        if not p.is_absolute():
            p = Path(os.getcwd()) / p
        # If the caller gave a bare parent, still nest a timestamped run folder so
        # repeated runs don't collide; if they gave a leaf, honor it verbatim.
        return p
    return (Path(os.getcwd()) / "facet_runs" / f"{safe}-{ts}").resolve()


def run_facet_yaml(
    workflow: Any,
    dump_location: str | None = None,
    name: str = "",
    reset_env_after: bool = False,
) -> dict[str, Any]:
    """Run one composed AGENT.md workflow via the unified entrance (background).

    Returns {ok, dump_location, pid, n_steps, workflow, log_hint}. The
    dump_location is the handle for poll_facet_yaml / verify_facet_yaml /
    stop_facet_yaml.
    """
    try:
        steps = _normalize_workflow(workflow)
    except Exception as exc:
        return {"ok": False, "error": f"could not parse workflow: {exc}"}
    if not steps:
        return {"ok": False, "error": "workflow has no steps"}

    facet_py = os.environ.get("FACET_VENV_PY")
    if not facet_py or not Path(facet_py).is_file():
        return {"ok": False, "error": "FACET_VENV_PY not set/executable (see launch_acr.sh)"}

    d = _resolve_dump_location(dump_location, name)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return {"ok": False, "error": f"could not create dump_location {d}: {exc}"}
    (d / "workflow.yaml").write_text(yaml.safe_dump(steps, sort_keys=False))

    # Build the unified-entrance command; run with cwd=dump_location so BOTH the
    # runner's log and its combined xopt dump land inside the run folder. Wrap in
    # bash to capture the exit code for poll_facet_yaml.
    reset_flag = " --reset_env_after" if reset_env_after else ""
    inner = (
        f"{shlex.quote(facet_py)} -m autonomous_control.facet.runner workflow.yaml "
        f"--dump_location . --logging_level INFO{reset_flag}; "
        f"echo $? > runner_exit.code"
    )
    log_fp = open(d / "worker.log", "wb")
    try:
        proc = subprocess.Popen(
            ["bash", "-c", inner],
            cwd=str(d), stdout=log_fp, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True,
            env=os.environ.copy(),
        )
    except Exception as exc:
        log_fp.close()
        return {"ok": False, "error": f"failed to spawn runner: {exc}"}

    (d / "handle.json").write_text(json.dumps({
        "pid": proc.pid, "started_at": datetime.now().isoformat(),
        "reset_env_after": reset_env_after, "python": facet_py,
    }, indent=2))

    return {
        "ok": True, "dump_location": str(d), "pid": proc.pid,
        "n_steps": len(steps), "workflow": steps,
        "log_hint": "poll_facet_yaml(dump_location) to stream the runner log",
    }


# ── poll ──────────────────────────────────────────────────────────────

def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False


def _runner_log(d: Path) -> Path | None:
    logs = sorted(d.glob("automatic_workflow_*.log"))
    return logs[-1] if logs else (d / "worker.log" if (d / "worker.log").is_file() else None)


def _xopt_dump(d: Path) -> Path | None:
    dumps = sorted(d.glob("automatic_workflow_xopt_*.yaml"))
    return dumps[-1] if dumps else None


def poll_facet_yaml(dump_location: str, since_line: int = 0) -> dict[str, Any]:
    """Tail the unified-entrance run: new log lines (≥ since_line), whether it's
    still running, and — when finished — the exit code + the combined xopt dump
    path. Pass the returned `next_line` back to keep tailing."""
    d = Path(dump_location)
    if not d.is_dir():
        return {"ok": False, "error": f"no such run: {dump_location}"}
    handle = {}
    if (d / "handle.json").is_file():
        try:
            handle = json.loads((d / "handle.json").read_text())
        except Exception:
            pass
    log = _runner_log(d)
    lines = log.read_text(errors="replace").splitlines() if log and log.is_file() else []
    new = lines[since_line:]

    exit_code = None
    exit_file = d / "runner_exit.code"
    if exit_file.is_file():
        try:
            exit_code = int(exit_file.read_text().strip())
        except Exception:
            exit_code = -1
    pid = handle.get("pid")
    running = bool(pid and _pid_alive(pid)) and exit_code is None
    done = exit_code is not None or (pid is not None and not _pid_alive(pid))

    return {
        "ok": True, "dump_location": str(d), "running": running, "done": done,
        "exit_code": exit_code,
        "succeeded": (exit_code == 0) if exit_code is not None else None,
        "log_lines": new, "next_line": since_line + len(new),
        "log_file": str(log) if log else None,
        "xopt_dump": str(_xopt_dump(d)) if _xopt_dump(d) else None,
    }


def stop_facet_yaml(dump_location: str) -> dict[str, Any]:
    """SIGTERM the runner subprocess (whole process group)."""
    d = Path(dump_location)
    if not (d / "handle.json").is_file():
        return {"ok": False, "error": f"no handle for {dump_location}"}
    handle = json.loads((d / "handle.json").read_text())
    pid = handle.get("pid")
    if not pid or not _pid_alive(pid):
        return {"ok": True, "status": "already_gone", "pid": pid}
    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except Exception:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception as exc:
            return {"ok": False, "error": f"SIGTERM failed: {exc}"}
    return {"ok": True, "status": "sigterm_sent", "pid": pid,
            "note": "the runner does NOT restore the beam on kill; the operator owns recovery"}


# ── verify (read the runner's combined xopt dump) ─────────────────────

def _reconstruct(xopt_dump: dict):
    """From an Xopt model_dump, return (VOCS, DataFrame). Best-effort + robust to
    pandas serialization shape."""
    import pandas as pd
    from xopt import VOCS
    vocs = VOCS(**xopt_dump["vocs"])
    raw = xopt_dump.get("data")
    if isinstance(raw, str):
        from io import StringIO
        try:
            data = pd.read_json(StringIO(raw))
        except Exception:
            data = pd.DataFrame()
    elif isinstance(raw, list):
        data = pd.DataFrame(raw)
    elif isinstance(raw, dict):
        data = pd.DataFrame(raw)
    else:
        data = pd.DataFrame()
    return vocs, data


def _extract_metrics(vocs, data, step_type: str) -> dict:
    """Feasible-best objective (via select_best) + n_evals + the derived extras the
    stage verifiers read (n_evals / min_joint_bmag / initial_rms_x)."""
    import math
    n_evals = int(len(data))
    summary: dict[str, Any] = {"n_evals": n_evals, "objective": None,
                               "best_metric": float("nan"), "feasible": None}
    extras: dict[str, Any] = {"n_evals": n_evals}
    best_idx = None

    objectives = list(getattr(vocs, "objectives", {}) or {})
    if objectives and n_evals:
        obj = objectives[0]
        summary["objective"] = obj
        try:
            from xopt.vocs import select_best
            idx, val = select_best(vocs, data)[:2]
            best_idx = list(idx)[0]
            summary["best_metric"] = float(val[0]) if hasattr(val, "__len__") else float(val)
            summary["feasible"] = True
        except Exception:
            # no feasible point (or select_best unhappy) — fall back to raw objective min
            if obj in data:
                col = data[obj].dropna()
                if not col.empty:
                    best_idx = col.idxmin()
                    summary["best_metric"] = float(col.loc[best_idx])
                    summary["feasible"] = False
        # energy-spread relative improvement needs the first rms_x
        if obj in data and n_evals:
            first = data[obj].dropna()
            if not first.empty:
                extras["initial_rms_x"] = float(first.iloc[0])
    elif n_evals:
        best_idx = data.index[-1]  # BAX / no scalar objective: last row

    if best_idx is not None:
        row = data.loc[best_idx].to_dict()
        summary["best_row"] = {k: (float(v) if isinstance(v, (int, float)) and math.isfinite(v) else v)
                               for k, v in row.items()}
        summary["best_inputs"] = {k: row.get(k) for k in getattr(vocs, "variable_names", []) if k in row}
        # min_joint_bmag: the smallest bmag-ish column value at the best row
        bmags = [float(v) for k, v in row.items()
                 if "bmag" in k.lower() and isinstance(v, (int, float)) and math.isfinite(v)]
        if bmags:
            extras["min_joint_bmag"] = min(bmags)
    summary["best_metric"] = summary["best_metric"]
    return {"summary": summary, "extras": extras, "best_idx": best_idx}


def verify_facet_yaml(
    dump_location: str,
    step_type: str,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the runner's combined xopt dump, extract the feasible-best metric for
    `step_type`, and apply the existing stage verifier. Returns {ok, verdict,
    metrics, stage}. `metrics` is always returned (objective, best_metric,
    n_evals, best_row, best_inputs) so the skill can judge even when the codified
    verifier can't."""
    import verifier as _verifier

    d = Path(dump_location)
    dump_path = _xopt_dump(d)
    if not dump_path:
        return {"ok": False, "error": f"no combined xopt dump in {dump_location} "
                f"(did the run finish? check poll_facet_yaml)"}
    try:
        dump = yaml.safe_load(dump_path.read_text()) or {}
    except Exception as exc:
        return {"ok": False, "error": f"failed to read {dump_path}: {exc}"}

    # locate the step's Xopt serialization (match by step_type; else the last)
    handlers = dump.get("task_handlers", {})
    record = None
    for recs in handlers.values():
        for r in recs:
            if r.get("step_type") == step_type:
                record = r
    if record is None:
        flat = [r for recs in handlers.values() for r in recs]
        record = flat[-1] if flat else None
    if record is None:
        return {"ok": False, "error": f"no step record in {dump_path.name}"}

    try:
        vocs, data = _reconstruct(record["xopt"])
        m = _extract_metrics(vocs, data, step_type)
    except Exception as exc:
        return {"ok": False, "error": f"could not extract metrics: {exc}",
                "xopt_dump": str(dump_path)}

    stage = _ALIAS.get(step_type, step_type)
    result = {
        "ok": True, "stage_name": stage,
        "best_metric": m["summary"]["best_metric"],
        "best_inputs": m["summary"].get("best_inputs", {}),
        "extras": m["extras"],
    }
    vfn = _verifier.VERIFIERS.get(stage)
    if vfn is not None:
        verdict = vfn(result, thresholds or {})
    else:
        verdict = {"ok": True, "reason": f"{step_type} completed (no codified verifier)",
                   "metric": m["summary"]["best_metric"]}
    verdict["stage_name"] = stage

    return {"ok": True, "step_type": step_type, "stage": stage,
            "verdict": verdict, "metrics": m["summary"], "xopt_dump": str(dump_path)}


# ── pre-check ─────────────────────────────────────────────────────────

def check_facet_state(pvs: list[str] | None = None) -> dict[str, Any]:
    """Pre-check: caget a set of machine PVs (in the FACET venv) and return their
    values. The skill supplies the PVs relevant to the phase it's about to run
    (from the routine's own PV set / AGENT.md); a small default is used otherwise.
    Read-only — never writes."""
    facet_py = os.environ.get("FACET_VENV_PY")
    if not facet_py or not Path(facet_py).is_file():
        return {"ok": False, "error": "FACET_VENV_PY not set/executable"}
    pvs = pvs or [
        "BEND:IN10:661:BACT",   # spectrometer dipole (energy-spread phase gate)
        "TCAV:IN10:400:MODECFG",  # TCAV mode (should be STDBY unless tcav phase)
    ]
    snippet = (
        "import json,sys\n"
        "from epics import caget\n"
        "pvs=json.loads(sys.argv[1])\n"
        "out={p:caget(p, timeout=2.0) for p in pvs}\n"
        "print(json.dumps({k:(None if v is None else (float(v) if isinstance(v,(int,float)) else str(v))) for k,v in out.items()}))\n"
    )
    try:
        proc = subprocess.run(
            [facet_py, "-c", snippet, json.dumps(pvs)],
            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
        )
    except Exception as exc:
        return {"ok": False, "error": f"caget subprocess failed: {exc}"}
    if proc.returncode != 0:
        return {"ok": False, "error": "caget failed", "stderr": proc.stderr[-800:]}
    try:
        values = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:
        return {"ok": False, "error": f"could not parse caget output: {exc}",
                "raw": proc.stdout[-800:]}
    disconnected = [p for p, v in values.items() if v is None]
    return {"ok": True, "values": values, "disconnected": disconnected,
            "note": "None = PV disconnected/no beam-sync; interpret per phase"}

"""
Auto-tune campaign primitives for the propose-and-run-sequential
optimization flow driven by the /auto-tune skill.

A *campaign* is a directory under `${OTTER_ROOT}/_agent_data/auto_tune/`
that holds:
    meta.json         — campaign metadata (objective, budget, etc.)
    current.yaml      — the currently-active routine YAML; the Badger
                        GUI watches this file (via `badger run
                        --watch-routine`) and swaps to a new routine
                        whenever the file is rewritten.
    live.jsonl        — append-only per-evaluation log emitted by the
                        Badger subprocess (BADGER_LIVE_LOG_PATH).
    handle.json       — { campaign_id, pid, started_at, ... }; lets
                        callers reconnect after an MCP server restart.

All state is on disk so the MCP server can be killed/restarted without
losing track of an in-flight Badger run.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from env_loader import find_facility_config

logger = logging.getLogger(__name__)

OTTER_ROOT = Path(os.environ.get("OTTER_ROOT", ".")).resolve()
AUTO_TUNE_ROOT = (OTTER_ROOT / "_agent_data" / "auto_tune").resolve()
AUTO_TUNE_ROOT.mkdir(parents=True, exist_ok=True)


# ── Campaign workspace ────────────────────────────────────────────────


def _campaign_dir(campaign_id: str) -> Path:
    d = AUTO_TUNE_ROOT / campaign_id
    return d


def start_campaign(
    objective: str,
    total_budget: int = 200,
    stage_budget: int = 50,
    target_objective: float | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Initialize a new campaign workspace. Returns its meta dict."""
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    safe_obj = "".join(c if c.isalnum() or c in "-_" else "_" for c in objective)[:40]
    campaign_id = f"{safe_obj}-{ts}"
    d = _campaign_dir(campaign_id)
    d.mkdir(parents=True, exist_ok=False)

    meta = {
        "campaign_id": campaign_id,
        "objective": objective,
        "total_budget": total_budget,
        "stage_budget": stage_budget,
        "target_objective": target_objective,
        "notes": notes,
        "started_at": ts,
        "rounds": [],   # appended by record_round_complete()
    }
    (d / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def _read_meta(campaign_id: str) -> dict[str, Any]:
    return json.loads((_campaign_dir(campaign_id) / "meta.json").read_text())


def _write_meta(campaign_id: str, meta: dict[str, Any]) -> None:
    (_campaign_dir(campaign_id) / "meta.json").write_text(json.dumps(meta, indent=2))


# ── Run lifecycle ─────────────────────────────────────────────────────


def run_routine_live(
    routine_path: str,
    campaign_id: str,
    auto_run: bool = True,
) -> dict[str, Any]:
    """
    For round 1 of a campaign: copies routine into the campaign workspace
    AND launches `badger run --gui --auto-run --watch-routine current.yaml`
    so the GUI window pops up.
    For round k>1: just overwrites current.yaml so the GUI's file watcher
    reloads the new routine (no new GUI process spawned).
    """
    src = Path(routine_path).expanduser().resolve()
    if not src.is_file():
        return {"ok": False, "error": f"routine not found: {routine_path}"}

    d = _campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}

    current = d / "current.yaml"
    live_log = d / "live.jsonl"
    handle_file = d / "handle.json"

    # Copy routine into the campaign's current.yaml. Truncate live log
    # so the next poll_run starts fresh for this round.
    shutil.copy2(src, current)
    live_log.write_text("")

    handle = None
    if handle_file.is_file():
        try:
            handle = json.loads(handle_file.read_text())
        except Exception:
            handle = None

    # Round 1 (or recovery): no Badger process recorded → spawn one.
    needs_spawn = True
    if handle:
        pid = handle.get("pid")
        if pid and _pid_alive(pid):
            needs_spawn = False  # GUI already running → file watcher takes it from here

    if not needs_spawn:
        return {
            "ok": True,
            "campaign_id": campaign_id,
            "current_routine": str(current),
            "live_log": str(live_log),
            "pid": handle["pid"],
            "spawned_now": False,
            "round_index": _next_round_index(handle),
        }

    # Pick facility config for the env so plugin root is right.
    import yaml as _yaml
    with open(current) as f:
        routine_data = _yaml.safe_load(f) or {}
    env_name = (routine_data.get("environment") or {}).get("name")
    facility_cfg = None
    if env_name:
        info = find_facility_config(env_name)
        if info is not None:
            facility_cfg = info[1]

    # Same launcher pinning as routine_runner: OTTER_BADGER_BIN beats
    # PATH lookup so deployments can route through a wrapper shim.
    badger_bin = os.environ.get("OTTER_BADGER_BIN") or shutil.which("badger")
    if not badger_bin:
        return {"ok": False, "error": "badger CLI not found on PATH"}
    if not (os.path.isfile(badger_bin) and os.access(badger_bin, os.X_OK)):
        return {"ok": False, "error": f"badger launcher not executable: {badger_bin}"}

    stop_sentinel = d / "stop.flag"
    cmd = [badger_bin]
    if facility_cfg:
        cmd.extend(["-cf", facility_cfg])
    cmd.extend([
        "run", str(current),
        "--gui",
        "--watch-routine", str(current),
        "--watch-stop", str(stop_sentinel),
    ])
    if auto_run:
        cmd.append("--auto-run")

    env = os.environ.copy()
    env["BADGER_LIVE_LOG_PATH"] = str(live_log)

    log_path = d / "badger-stdout.log"
    log_fp = open(log_path, "wb")

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=log_fp,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            env=env,
        )
    except Exception as exc:
        log_fp.close()
        return {"ok": False, "error": f"failed to spawn badger: {exc}"}

    handle = {
        "campaign_id": campaign_id,
        "pid": proc.pid,
        "started_at": datetime.now().isoformat(),
        "command": cmd,
        "stdout_log": str(log_path),
        "live_log": str(live_log),
        "round_count": 1,
    }
    handle_file.write_text(json.dumps(handle, indent=2))

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "current_routine": str(current),
        "live_log": str(live_log),
        "pid": proc.pid,
        "spawned_now": True,
        "round_index": 1,
    }


def _next_round_index(handle: dict | None) -> int:
    if handle is None:
        return 1
    return int(handle.get("round_count", 1)) + 1


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False
    except Exception:
        return False


def _handle_path(campaign_id: str) -> Path:
    return _campaign_dir(campaign_id) / "handle.json"


def _read_handle(campaign_id: str) -> dict[str, Any] | None:
    p = _handle_path(campaign_id)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def control_run(campaign_id: str, action: str = "stop") -> dict[str, Any]:
    """
    Control the campaign's Badger GUI process.

    Actions:
      "stop"  (default) — graceful stop of the current optimization
                          run; the GUI WINDOW STAYS OPEN. Writes a
                          sentinel file the GUI watches; the GUI emits
                          its internal stop signal (same as clicking
                          the Stop button) so the run_monitor reaches
                          its normal `finished` flow and the UI updates
                          to "Stopped". Use this between rounds — the
                          window is then ready for `run_routine_live`
                          to swap in the next routine.
      "close"           — SIGTERM the GUI process; window closes.
                          Use at end-of-campaign or to abandon.
    """
    d = _campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}
    handle = _read_handle(campaign_id)
    if not handle:
        return {"ok": False, "error": f"no handle for campaign {campaign_id}"}
    pid = handle.get("pid")
    if not pid:
        return {"ok": False, "error": "handle missing pid"}

    if action == "stop":
        if not _pid_alive(pid):
            return {"ok": True, "status": "gui_already_gone", "pid": pid}
        sentinel = d / "stop.flag"
        try:
            sentinel.write_text(str(datetime.now()))
        except Exception as exc:
            return {"ok": False, "error": f"failed to write stop sentinel: {exc}"}

        # Block briefly until the GUI consumes the sentinel (deletes it).
        # Returning immediately would let the agent overwrite current.yaml
        # for the next round before the previous run has finished shutting
        # down, racing the GUI's reload path with stale routine_runner
        # state. 10 s is more than enough — the GUI processes the sentinel
        # in <100 ms; the rest is the subprocess archiving its run.
        consumed = False
        for _ in range(100):
            if not sentinel.is_file():
                consumed = True
                break
            time.sleep(0.1)
        # Even after the sentinel is gone, give the run_monitor a brief
        # moment to finalize (archive + signals propagation).
        if consumed:
            time.sleep(0.5)

        return {
            "ok": True,
            "status": "stopped" if consumed else "stop_signaled_timeout",
            "pid": pid,
            "sentinel_consumed": consumed,
        }

    if action == "close":
        if not _pid_alive(pid):
            return {"ok": True, "status": "already_closed", "pid": pid}
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception as exc:
            return {"ok": False, "error": f"SIGTERM failed: {exc}"}
        return {"ok": True, "status": "sigterm_sent", "pid": pid}

    return {
        "ok": False,
        "error": f"unsupported action: {action} (use 'stop' or 'close')",
    }


# ── Live polling ──────────────────────────────────────────────────────


def _load_jsonl(path: Path, since_iter: int = 0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not path.is_file():
        return out
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            it = int(row.get("iteration", -1))
            if it >= since_iter:
                out.append(row)
    return out


def poll_run(
    campaign_id: str,
    since_iter: int = 0,
) -> dict[str, Any]:
    """
    Return new evaluations since `since_iter` plus a summary of the
    run's status and (if known) the objective direction we're trying
    to optimize.
    """
    d = _campaign_dir(campaign_id)
    if not d.is_dir():
        return {"ok": False, "error": f"campaign not found: {campaign_id}"}
    live_log = d / "live.jsonl"
    handle = _read_handle(campaign_id)

    rows = _load_jsonl(live_log, since_iter=since_iter)
    all_rows = _load_jsonl(live_log, since_iter=0)
    n_total = len(all_rows)

    # status
    if handle and handle.get("pid") and _pid_alive(handle["pid"]):
        status = "running"
    elif n_total > 0:
        status = "stopped"
    else:
        status = "idle"

    # find best by 'is_optimal' flag emitted by Badger; fall back to
    # last row if no row was ever flagged (e.g. all infeasible).
    best = None
    for r in all_rows:
        if r.get("is_optimal"):
            best = r
    if best is None and all_rows:
        best = all_rows[-1]

    # Evaluations-since-best
    evals_since_best = 0
    if best is not None:
        best_iter = int(best.get("iteration", -1))
        evals_since_best = max(0, n_total - 1 - best_iter)

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "status": status,
        "n_total": n_total,
        "since_iter": since_iter,
        "new_rows": rows,
        "best": best,
        "evals_since_best": evals_since_best,
    }


def get_best_point(campaign_id: str) -> dict[str, Any]:
    """
    Best evaluation from the campaign's live log: { vars, objectives,
    iteration, timestamp, is_optimal }. Filters routine metadata fields.
    """
    d = _campaign_dir(campaign_id)
    live_log = d / "live.jsonl"
    rows = _load_jsonl(live_log)
    if not rows:
        return {"ok": False, "error": "no evaluations recorded yet"}

    best_row = None
    for r in rows:
        if r.get("is_optimal"):
            best_row = r
    if best_row is None:
        best_row = rows[-1]

    # Identify which keys are vars vs objectives vs constraints.
    # The live JSONL row is the DataFrame row.to_dict() — keys are PV
    # names + objective names + observable names + constraint names +
    # timestamp/live/iteration/is_optimal. To split them, read the
    # current.yaml.
    import yaml as _yaml
    current = d / "current.yaml"
    if current.is_file():
        try:
            routine_data = _yaml.safe_load(current.read_text()) or {}
            vocs = routine_data.get("vocs") or {}
            var_names = list((vocs.get("variables") or {}).keys())
            obj_names = list((vocs.get("objectives") or {}).keys())
        except Exception:
            var_names, obj_names = [], []
    else:
        var_names, obj_names = [], []

    vars_out = {k: best_row[k] for k in var_names if k in best_row}
    objs_out = {k: best_row[k] for k in obj_names if k in best_row}

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "iteration": best_row.get("iteration"),
        "timestamp": best_row.get("timestamp"),
        "is_optimal": bool(best_row.get("is_optimal", False)),
        "vars": vars_out,
        "objectives": objs_out,
        "raw_row": best_row,
    }


def check_knob_boundaries(
    campaign_id: str,
    tolerance: float = 0.05,
) -> dict[str, Any]:
    """
    For each variable in the campaign's current.yaml, report whether the
    best value sits within `tolerance × (hi - lo)` of either bound, and
    suggest a shifted range for a follow-up round.

    Returns:
      {
        ok: True,
        any_at_boundary: bool,
        knobs: [
          {pv, best, lo, hi, at_low, at_high, suggested_range},
          ...
        ]
      }
    """
    best = get_best_point(campaign_id)
    if not best.get("ok"):
        return best

    import yaml as _yaml
    current = _campaign_dir(campaign_id) / "current.yaml"
    if not current.is_file():
        return {"ok": False, "error": "current.yaml missing"}

    routine_data = _yaml.safe_load(current.read_text()) or {}
    variables = (routine_data.get("vocs") or {}).get("variables") or {}

    knobs: list[dict[str, Any]] = []
    any_at_boundary = False
    for pv, bounds in variables.items():
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            continue
        lo, hi = float(bounds[0]), float(bounds[1])
        if hi <= lo:
            continue
        width = hi - lo
        best_val = best["vars"].get(pv)
        if best_val is None:
            continue
        best_val = float(best_val)
        at_low = (best_val - lo) / width < tolerance
        at_high = (hi - best_val) / width < tolerance
        if at_low or at_high:
            any_at_boundary = True

        # Suggested shift: re-center on best_val, keep current width
        suggested_lo = best_val - width / 2.0
        suggested_hi = best_val + width / 2.0
        knobs.append({
            "pv": pv,
            "best": best_val,
            "lo": lo,
            "hi": hi,
            "at_low": at_low,
            "at_high": at_high,
            "suggested_range": [suggested_lo, suggested_hi],
        })

    return {
        "ok": True,
        "campaign_id": campaign_id,
        "any_at_boundary": any_at_boundary,
        "knobs": knobs,
    }


# ── Knob impact ranking from historical runs ──────────────────────────


def rank_knobs_by_impact(
    archive: "BadgerArchiveDataSource",
    objective: str,
    beamline: str | None = None,
    env: str | None = None,
    top_k: int = 20,
) -> dict[str, Any]:
    """
    Mine the cached archive index for the impact of each knob on the
    given objective. Returns an ordered list with a heuristic score.

    Scoring (intentionally simple for v1):
      For each run that optimizes `objective`:
        gain = abs(final_obj - initial_obj)
        For each var v in that run:
          impact[v] += gain
          n_runs[v] += 1
      score(v) = impact[v]
      suggested_range(v) = median (lo, hi) seen across runs

    `frequency_at_boundary` is left out for v1 — would need to walk
    the full run YAMLs.
    """
    if not archive.index:
        return {"ok": False, "error": "archive index not built"}

    rows = [r for r in archive.index["runs"]
            if any(objective in obj_dict for obj_dict in r.get("objectives", []))]
    if beamline:
        rows = [r for r in rows if r.get("beamline") == beamline]
    if env:
        rows = [r for r in rows if r.get("badger_environment") == env]

    if not rows:
        return {
            "ok": True,
            "objective": objective,
            "n_runs_matched": 0,
            "knobs": [],
        }

    impact: dict[str, float] = {}
    n_runs: dict[str, int] = {}
    lo_seen: dict[str, list[float]] = {}
    hi_seen: dict[str, list[float]] = {}

    for r in rows:
        initial = (r.get("initial_objective_values") or {}).get(objective)
        final = (r.get("final_objective_values") or {}).get(objective)
        if not isinstance(initial, (int, float)) or not isinstance(final, (int, float)):
            continue
        gain = abs(final - initial)
        for var_dict in r.get("variables", []):
            if not isinstance(var_dict, dict):
                continue
            for v, rng in var_dict.items():
                impact[v] = impact.get(v, 0.0) + gain
                n_runs[v] = n_runs.get(v, 0) + 1
                if isinstance(rng, (list, tuple)) and len(rng) == 2:
                    lo_seen.setdefault(v, []).append(float(rng[0]))
                    hi_seen.setdefault(v, []).append(float(rng[1]))

    def _median(xs: list[float]) -> float:
        xs = sorted(xs)
        n = len(xs)
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0

    knobs = []
    for v, sc in impact.items():
        suggested = None
        if v in lo_seen and v in hi_seen:
            suggested = [_median(lo_seen[v]), _median(hi_seen[v])]
        knobs.append({
            "pv": v,
            "score": sc,
            "n_runs": n_runs[v],
            "suggested_range": suggested,
        })
    knobs.sort(key=lambda k: k["score"], reverse=True)
    knobs = knobs[:top_k]

    return {
        "ok": True,
        "objective": objective,
        "n_runs_matched": len(rows),
        "knobs": knobs,
    }

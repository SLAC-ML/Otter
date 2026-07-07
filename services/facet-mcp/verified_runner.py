"""
Verified YAML-workflow engine for FACET-II auto-tune (v2).

Adopts autonomous-control's AGENT.md pattern — a YAML list of steps, each a
`{type, params}` mapping — but wraps every step in the check → run → verify →
retry loop that the upstream runner lacks. Reuses:

  * stage_dispatch.STAGES  — the routine wrappers (env, sd, params) -> (best_inputs,
                             best_metric, dump, extras); all the v1 call adaptation.
  * verifier.VERIFIERS     — the per-stage pass/fail criteria.
  * autonomous_control.facet.env_utils — capture/restore/reset_env for safety.

YAML shape (backward-compatible with AGENT.md's bare list):

    defaults:
      retry:   { max_attempts: 2 }
      on_fail: pause            # pause | stop | continue
    steps:
      - type: optimize_laser_steering
        params:   { n_steps: 30 }
        verify:   { min_n_evals: 30 }
        retry:    { max_attempts: 2, relax: { n_steps: "+20" } }
      - type: minimize_injector_emittance
        requires: [optimize_laser_steering]        # CHECK: prior step passed
        params:   { n_steps: 3 }
        verify:   { target_emittance: 1.5, bmag_max: 1.5 }
        retry:    { max_attempts: 2, relax_verify: { target_emittance: 1.8 } }

`type` accepts the AGENT.md canonical names OR the v1 stage names. A step with
no `verify` block (or a run-only type like measure_emittance / l0_phasing) is
verified by completion (passes iff it ran cleanly).
"""

from __future__ import annotations

import importlib
import json
import time
import traceback
from pathlib import Path
from typing import Any

import stage_dispatch
import verifier
from autonomous_control.facet import env_utils


# AGENT.md canonical type -> v1 stage name (reuse stage_dispatch runner + verifier)
_ALIAS = {
    "optimize_laser_steering":      "laser_steering",
    "optimize_schottky":            "schottky",
    "minimize_injector_emittance":  "emittance_opt",
    "optimize_alignment":           "beam_steering",
    "tcav_phasing":                 "tcav_phasing",
    "minimize_energy_spread":       "energy_spread",
    "run_automatic_6d_measurement": "6d_diagnostic",
}

# AGENT.md-only, run-only types (no v1 stage). LAZY-imported: measure_emittance /
# l0_phasing pull machine-only deps (l0_phasing -> F2_pytools) that aren't
# importable off the FACET network, so only import when a workflow uses them.
_RUN_ONLY = {
    "measure_emittance": ("autonomous_control.facet.auto_emittance", "measure_emittance"),
    "l0_phasing":        ("autonomous_control.facet.l0_phasing", "l0_phasing"),
}


def _resolve(stype: str):
    """Return (run_fn(env, sd, params) -> 4-tuple, verify_fn or None, stage_label)."""
    stage = _ALIAS.get(stype, stype)
    if stage in stage_dispatch.STAGES:
        return stage_dispatch.STAGES[stage], verifier.VERIFIERS.get(stage), stage
    if stype in _RUN_ONLY:
        # Run-only step: import the handler lazily, call it directly, verify by
        # completion. (Lazy so importing this module never pulls F2_pytools.)
        modname, fnname = _RUN_ONLY[stype]
        handler = getattr(importlib.import_module(modname), fnname)

        def run_fn(env, sd, params, _h=handler, _t=stype):
            _h(env, **params)
            dump = next(Path(sd).glob("*.yaml"), None) or next(Path(sd).glob("*.h5"), None)
            return {}, float("nan"), dump, {"handler": _t}

        return run_fn, None, stype
    raise ValueError(f"unknown workflow step type: {stype!r}")


def _completion_verify(result: dict, thresholds: dict | None):
    if result.get("ok"):
        return {"ok": True, "reason": "completed"}
    return {"ok": False, "reason": "did not complete cleanly"}


def _isnum(x):
    try:
        float(x); return True
    except (TypeError, ValueError):
        return False


def _apply_relax(base: dict, relax: dict | None) -> dict:
    """Merge a relax map into a params/thresholds dict. String values '+N' / '*F'
    apply a numeric delta/scale to the existing value; everything else is a
    straight replacement."""
    out = dict(base or {})
    for k, v in (relax or {}).items():
        if isinstance(v, str) and v[:1] in "+*" and _isnum(v[1:]) and _isnum(out.get(k)):
            cur = float(out[k])
            out[k] = cur + float(v[1:]) if v[0] == "+" else cur * float(v[1:])
        else:
            out[k] = v
    return out


def _on_fail(step: dict, defaults: dict) -> str:
    return step.get("on_fail") or defaults.get("on_fail") or "pause"


def _safe_restore(env, snapshot, log):
    if snapshot is None:
        return
    try:
        env_utils.restore_env_state(env, snapshot)
        log("restored env to the pre-workflow snapshot")
    except Exception as exc:
        log(f"warning: restore_env_state failed: {exc}")


def run_workflow(env, workflow, wf_dir, should_stop=lambda: False, log=print):
    """Run a verified YAML workflow against a live env. Writes per-step
    result.json/verdict.json + a top-level workflow.json + streams live.jsonl.
    Returns the per-step status list."""
    wf_dir = Path(wf_dir)
    if isinstance(workflow, dict):
        defaults = workflow.get("defaults", {}) or {}
        steps = workflow.get("steps") or []
    else:
        defaults, steps = {}, (workflow or [])

    snapshot = None
    try:
        snapshot = env_utils.capture_env_state(env)
        log(f"captured env snapshot ({len(snapshot)} variables)")
    except Exception as exc:
        log(f"warning: capture_env_state failed: {exc}")

    status_list: list[dict] = []

    def _write_status(cur=None):
        (wf_dir / "workflow.json").write_text(
            json.dumps({"steps": status_list, "current": cur,
                        "n_steps": len(steps)}, indent=2, default=str)
        )

    def _tee(row):
        try:
            with open(wf_dir / "live.jsonl", "a") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except Exception:
            pass

    _write_status()

    for i, raw in enumerate(steps, 1):
        if should_stop():
            log("stop requested — halting workflow")
            _tee({"event": "stopped", "at_step": i})
            break

        step = dict(raw)
        stype = step.get("type")
        sd = wf_dir / f"{i:02d}_{stype}"
        sd.mkdir(parents=True, exist_ok=True)
        entry = {"index": i, "type": stype, "status": "running", "attempts": 0}
        status_list.append(entry)
        _write_status(cur=i)
        _tee({"step": i, "type": stype, "event": "start"})

        # ── CHECK (precondition): required prior steps must have passed ──
        requires = step.get("requires") or []
        passed = {s["type"] for s in status_list if s["status"] == "pass"}
        unmet = [r for r in requires if r not in passed]
        if unmet:
            entry["status"] = "skipped"
            entry["reason"] = f"precondition unmet: requires {unmet}"
            _write_status(cur=i)
            _tee({"step": i, "event": "skipped", "reason": entry["reason"]})
            if _on_fail(step, defaults) == "stop":
                break
            continue

        try:
            run_fn, verify_fn, stage = _resolve(stype)
        except Exception as exc:
            entry["status"] = "error"
            entry["reason"] = str(exc)
            _write_status(cur=i)
            _tee({"step": i, "event": "error", "error": str(exc)})
            if _on_fail(step, defaults) in ("stop", "pause"):
                break
            continue

        params = dict(step.get("params") or {})
        thresholds = dict(step["verify"]) if isinstance(step.get("verify"), dict) else {}
        retry = step.get("retry") or defaults.get("retry") or {}
        max_attempts = int(retry.get("max_attempts", 0))

        attempt = 0
        result = None
        verdict = None
        while True:
            entry["attempts"] = attempt + 1
            _write_status(cur=i)
            _tee({"step": i, "type": stype, "event": "attempt", "n": attempt + 1, "params": params})
            t0 = time.time()
            try:
                best_inputs, best_metric, dump, extras = run_fn(env, sd, params)
                result = {
                    "ok": True, "stage_name": stage, "best_inputs": best_inputs,
                    "best_metric": best_metric, "dump_path": str(dump) if dump else None,
                    "extras": extras or {}, "elapsed_s": time.time() - t0,
                }
            except Exception as exc:  # HARD error — no retry
                result = {
                    "ok": False, "stage_name": stage,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(), "elapsed_s": time.time() - t0,
                }
                (sd / "result.json").write_text(json.dumps(result, indent=2, default=str))
                entry["status"] = "error"
                entry["reason"] = result["error"]
                _tee({"step": i, "event": "error", "error": result["error"]})
                break

            (sd / "result.json").write_text(json.dumps(result, indent=2, default=str))
            verdict = (verify_fn or _completion_verify)(result, thresholds)
            (sd / "verdict.json").write_text(json.dumps(verdict, indent=2, default=str))
            _tee({"step": i, "event": "verify", "ok": verdict.get("ok"),
                  "reason": verdict.get("reason"), "metric": result.get("best_metric")})

            if verdict.get("ok"):
                entry["status"] = "pass"
                entry["metric"] = result.get("best_metric")
                entry["reason"] = verdict.get("reason")
                break

            attempt += 1
            if attempt > max_attempts:
                entry["status"] = "fail"
                entry["reason"] = verdict.get("reason")
                break

            params = _apply_relax(params, retry.get("relax"))
            thresholds = _apply_relax(thresholds, retry.get("relax_verify"))
            _tee({"step": i, "event": "retry", "n": attempt, "reason": verdict.get("reason")})

        _write_status(cur=i)

        # ── on_fail policy for a failed/errored step ──
        if entry["status"] in ("error", "fail"):
            act = _on_fail(step, defaults)
            entry["on_fail"] = act
            _write_status(cur=i)
            _tee({"step": i, "event": entry["status"], "on_fail": act,
                  "reason": entry.get("reason")})
            if act == "stop":
                _safe_restore(env, snapshot, log)
                break
            if act == "pause":
                _tee({"step": i, "event": "paused",
                      "note": "stage failed after retries — operator decision required"})
                break
            # act == "continue" → fall through to the next step

    _tee({"event": "workflow_end",
          "summary": {s["type"]: s["status"] for s in status_list}})
    _write_status(cur=None)
    return status_list

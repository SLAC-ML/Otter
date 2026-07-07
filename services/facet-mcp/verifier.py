"""
Per-stage success verification.

Reads `result.json` from a stage subdir and applies the stage's
pass/fail criterion. Returns `{ok, metric, threshold, reason, ...}`.

Thresholds are a mix of:
  (a) absolute targets — e.g. `norm < 1.0`, `offset < 1e-2`
  (c) physics-defined  — e.g. `min_joint_bmag < 1.5` (matching quality)

Each verifier accepts override `thresholds` (dict) so the skill can
relax/tighten after a failed retry.

Schottky is verification-skipped: it's a fixed-eval-count BOED scan
that simply runs and reports.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def _load_result(stage_dir: Path) -> dict[str, Any]:
    p = stage_dir / "result.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {}


def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except Exception:
        return False


# ── Per-stage verifiers ───────────────────────────────────────────────


def _verify_laser_steering(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    BAX solenoid alignment. The routine's VOCS has NO scalar objective (BAX
    optimizes an information-gain acquisition), so ``best_metric`` is NaN BY
    DESIGN. Success = the run completed cleanly AND ran at least ``min_n_evals``
    evaluations. Do NOT require a finite best_metric — that would fail every
    physically successful alignment (this is a completion-style verifier, like
    schottky).

    Override `min_n_evals` to require at least that many evaluations.
    """
    t = thresholds or {}
    min_n_evals = int(t.get("min_n_evals", 30))
    n_evals = int(result.get("extras", {}).get("n_evals", 0))
    if not result.get("ok"):
        return _fail(None, None, "laser_steering did not complete cleanly", n_evals=n_evals)
    if n_evals < min_n_evals:
        return _fail(None, None, f"only {n_evals} evals < required {min_n_evals}", n_evals=n_evals)
    return _pass(None, None, f"BAX solenoid alignment completed ({n_evals} evals)", n_evals=n_evals)


def _verify_schottky(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    Schottky is fixed-eval-count. Pass if the run completed without raising;
    verifier just confirms result.json is present.
    """
    if not result.get("ok"):
        return _fail(None, None, "schottky did not complete cleanly")
    return _pass(None, None, "schottky scan completed (fixed-eval-count)",
                 n_evals=result.get("extras", {}).get("n_evals"))


def _verify_emittance_opt(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    Emittance optimization. Success criteria (combined):
      (a) emittance_mean < target_emittance (absolute, default 1.5 μm)
      (c) min_joint_bmag < bmag_max          (matching, default 1.5)

    Both must hold. Override either via `thresholds`.
    """
    t = thresholds or {}
    target_emittance = float(t.get("target_emittance", 1.5))
    bmag_max = float(t.get("bmag_max", 1.5))
    metric = result.get("best_metric")
    bmag = result.get("extras", {}).get("min_joint_bmag")
    if not _finite(metric):
        return _fail(metric, target_emittance, "emittance_mean not finite")
    metric = float(metric)
    if metric >= target_emittance:
        return _fail(metric, target_emittance,
                     f"emittance_mean {metric:.3f} ≥ {target_emittance}",
                     min_joint_bmag=bmag)
    if bmag is None or not _finite(bmag):
        return _fail(metric, target_emittance,
                     "min_joint_bmag not finite (matching quality unknown)")
    if float(bmag) >= bmag_max:
        return _fail(metric, target_emittance,
                     f"min_joint_bmag {bmag:.3f} ≥ {bmag_max} (poor matching)")
    return _pass(metric, target_emittance,
                 f"emittance {metric:.3f} < {target_emittance} AND bmag {bmag:.3f} < {bmag_max}",
                 min_joint_bmag=bmag)


def _verify_beam_steering(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    Extremum-seeking BPM-norm minimization. Pass if best `norm < target_norm`
    (default 1.0 — matches the script's inline target_value).
    """
    t = thresholds or {}
    target_norm = float(t.get("target_norm", 1.0))
    metric = result.get("best_metric")
    if not _finite(metric):
        return _fail(metric, target_norm, "norm not finite")
    metric = float(metric)
    if metric < target_norm:
        return _pass(metric, target_norm, f"norm {metric:.3f} < {target_norm}")
    return _fail(metric, target_norm, f"norm {metric:.3f} ≥ {target_norm}")


def _verify_tcav_phasing(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    TCAV phase optimization. Pass if best `offset < target_offset`
    (default 1e-2 — matches tcav_phasing.py's inline convergence test).
    """
    t = thresholds or {}
    target_offset = float(t.get("target_offset", 1e-2))
    metric = result.get("best_metric")
    if not _finite(metric):
        return _fail(metric, target_offset, "offset not finite")
    metric = float(metric)
    if metric < target_offset:
        return _pass(metric, target_offset, f"offset {metric:.4f} < {target_offset}")
    return _fail(metric, target_offset, f"offset {metric:.4f} ≥ {target_offset}")


def _verify_energy_spread(result: dict[str, Any], thresholds: dict[str, Any] | None):
    """
    Energy-spread (rms_x) minimization. Pass if EITHER:
      (a) absolute target: rms_x < target_rms_x         (no default — opt-in)
      (b) relative gain:   (initial - best) / initial ≥ min_relative_improvement
                                                        (default 0.30)
    """
    t = thresholds or {}
    target_rms = t.get("target_rms_x")  # may be None
    min_rel = float(t.get("min_relative_improvement", 0.30))
    metric = result.get("best_metric")
    initial = result.get("extras", {}).get("initial_rms_x")
    if not _finite(metric):
        return _fail(metric, target_rms, "rms_x not finite")
    metric = float(metric)
    if target_rms is not None:
        target_rms = float(target_rms)
        if metric < target_rms:
            return _pass(metric, target_rms,
                         f"rms_x {metric:.3f} < {target_rms}",
                         initial_rms_x=initial)
    if _finite(initial) and float(initial) > 0:
        initial = float(initial)
        rel = (initial - metric) / initial
        if rel >= min_rel:
            return _pass(metric, target_rms,
                         f"rms_x {initial:.3f} → {metric:.3f} ({rel*100:.1f}% reduction ≥ {min_rel*100:.0f}%)",
                         initial_rms_x=initial, relative_improvement=rel)
        return _fail(metric, target_rms,
                     f"only {rel*100:.1f}% reduction (need {min_rel*100:.0f}%)",
                     initial_rms_x=initial, relative_improvement=rel)
    return _fail(metric, target_rms,
                 "no absolute target and initial_rms_x unavailable")


VERIFIERS = {
    "laser_steering": _verify_laser_steering,
    "schottky":       _verify_schottky,
    "emittance_opt":  _verify_emittance_opt,
    "beam_steering":  _verify_beam_steering,
    "tcav_phasing":   _verify_tcav_phasing,
    "energy_spread":  _verify_energy_spread,
}


# ── Public API ────────────────────────────────────────────────────────


def verify_stage(
    stage_dir: Path,
    stage_name: str,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fn = VERIFIERS.get(stage_name)
    if fn is None:
        return {
            "ok": False,
            "error": f"no verifier for stage '{stage_name}' (known: {sorted(VERIFIERS)})",
        }
    result = _load_result(stage_dir)
    if not result:
        return {"ok": False, "error": f"no result.json in {stage_dir}"}
    out = fn(result, thresholds)
    out["stage_name"] = stage_name
    out["stage_dir"] = str(stage_dir)
    return out


# ── Internal builders ─────────────────────────────────────────────────


def _pass(metric, threshold, reason, **extra):
    return {
        "ok": True,
        "metric": metric,
        "threshold": threshold,
        "reason": reason,
        **extra,
    }


def _fail(metric, threshold, reason, **extra):
    return {
        "ok": False,
        "metric": metric,
        "threshold": threshold,
        "reason": reason,
        **extra,
    }

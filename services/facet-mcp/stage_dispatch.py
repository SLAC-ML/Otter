"""
Map a stage_name → the callable that runs that stage on a Badger env.

Each callable takes `(env, stage_dir, params)` and returns a tuple
`(best_inputs, best_metric, dump_path)`. Errors propagate; the worker
wraps them and writes a failure result.

Stage names are the public surface of the MCP tools. The mapping is the
sole place that knows which facet.* function backs which stage.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable

from xopt.vocs import select_best


# Type for stage callables. Returns: (best_inputs, best_metric, dump_path, extras)
StageCallable = Callable[
    [Any, Path, dict[str, Any]],
    tuple[dict[str, float], float, Path, dict[str, Any]],
]


def _xopt_best(X, metric_name: str | None = None) -> tuple[dict[str, float], float]:
    """Extract best (inputs, scalar metric) from an Xopt instance."""
    if X is None or X.data is None or X.data.empty:
        return {}, float("nan")
    # Prefer xopt's select_best when there are objectives; else use metric_name
    try:
        if X.vocs.n_objectives > 0:
            score, idx, inputs = select_best(X.vocs, X.data)
            obj_name = next(iter(X.vocs.objectives))
            best_metric = float(X.data.iloc[idx][obj_name])
            return dict(inputs), best_metric
    except Exception:
        pass
    if metric_name and metric_name in X.data:
        valid = X.data[metric_name].dropna()
        if not valid.empty:
            idx = valid.idxmin()
            inputs = X.data.loc[idx, X.vocs.variable_names].to_dict()
            return dict(inputs), float(X.data.loc[idx, metric_name])
    last = X.data.iloc[-1].to_dict()
    inputs = {k: last[k] for k in X.vocs.variable_names if k in last}
    return inputs, float("nan")


def _run_laser_steering(env, sd: Path, params: dict[str, Any]):
    from facet.laser_steering import optimize_solenoid_alignment
    X = optimize_solenoid_alignment(env, str(sd))
    inputs, metric = _xopt_best(X)
    dump = next(sd.glob("solenoid_alignment_opt_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_schottky(env, sd: Path, params: dict[str, Any]):
    from facet.auto_schottky import run_automatic_schottky_scan
    config = params.get("config")
    X = run_automatic_schottky_scan(env, dump_location=str(sd), config=config)
    inputs, metric = _xopt_best(X)
    dump = next(sd.glob("schottky_scan_data_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_emittance_opt(env, sd: Path, params: dict[str, Any]):
    from facet.emittance_opt import optimize_injector_emittance
    X = optimize_injector_emittance(env, str(sd))
    inputs, metric = _xopt_best(X, metric_name="emittance_mean")
    dump = next(sd.glob("5d_emittance_opt_*.yaml"), None)
    extras = {"n_evals": len(X.data) if X is not None else 0}
    # Surface min_joint_bmag of the best point (matching-quality proxy)
    try:
        if X is not None and "min_joint_bmag" in X.data:
            best_idx = X.data["emittance_mean"].dropna().idxmin()
            extras["min_joint_bmag"] = float(X.data.loc[best_idx, "min_joint_bmag"])
    except Exception:
        pass
    return inputs, metric, dump, extras


def _run_beam_steering(env, sd: Path, params: dict[str, Any]):
    from facet.alignment_opt_es import run_automatic_alignment
    screen = params.get("to_screen_name", "PROF571")
    n_steps = int(params.get("n_steps", 100))
    target_value = float(params.get("target_value", 1.0))
    region_fraction = float(params.get("region_fraction", 0.15))
    X = run_automatic_alignment(
        env,
        to_screen_name=screen,
        n_steps=n_steps,
        target_value=target_value,
        region_fraction=region_fraction,
        dump_location=str(sd),
    )
    inputs, metric = _xopt_best(X, metric_name="norm")
    dump = next(sd.glob(f"beam_steering_{screen}_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_tcav_phasing(env, sd: Path, params: dict[str, Any]):
    from facet.tcav_phasing import run_automatic_tcav_phasing
    X = run_automatic_tcav_phasing(env, dump_location=str(sd))
    inputs, metric = _xopt_best(X, metric_name="offset")
    dump = next(sd.glob("tcav_phasing_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_energy_spread(env, sd: Path, params: dict[str, Any]):
    from facet.e_spread_opt import optimize_energy_spread
    config = params.get("config")
    X = optimize_energy_spread(env, str(sd), config=config)
    inputs, metric = _xopt_best(X, metric_name="rms_x")
    dump = next(sd.glob("energy_spread_minimization_*.yaml"), None)
    extras = {"n_evals": len(X.data) if X is not None else 0}
    # Surface initial rms_x for relative-improvement verifiers
    try:
        if X is not None and "rms_x" in X.data and not X.data["rms_x"].empty:
            extras["initial_rms_x"] = float(X.data["rms_x"].iloc[0])
    except Exception:
        pass
    return inputs, metric, dump, extras


def _run_6d_diagnostic(env, sd: Path, params: dict[str, Any]):
    from facet.auto_6d import run_automatic_6d_measurement
    save_filename = sd / "6d_measurement.h5"
    data, tracking = run_automatic_6d_measurement(env, str(save_filename))
    return {}, 0.0, save_filename, {"keys": list(data.keys())}


STAGES: dict[str, StageCallable] = {
    "laser_steering":     _run_laser_steering,
    "schottky":           _run_schottky,
    "emittance_opt":      _run_emittance_opt,
    "beam_steering":      _run_beam_steering,
    "tcav_phasing":       _run_tcav_phasing,
    "energy_spread":      _run_energy_spread,
    "6d_diagnostic":      _run_6d_diagnostic,
}

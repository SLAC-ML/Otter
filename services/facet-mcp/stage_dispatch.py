"""
Map a stage_name → the callable that runs that stage on a Badger env.

Each callable takes `(env, stage_dir, params)` and returns a tuple
`(best_inputs, best_metric, dump_path, extras)`. Errors propagate; the worker
wraps them and writes a failure result.

Stage names are the public surface of the MCP tools. The mapping is the
sole place that knows which routine function backs which stage.

SOURCE OF THE ROUTINES
----------------------
The stage routines live in the `autonomous_control` package (rroussel's
autonomous-control repo, on `main`), editable-installed into `.venv`.
We import them as `autonomous_control.facet.<module>`. autonomous-control main
RENAMED most entry points relative to the old flat `facet.*` layout:

    laser_steering : optimize_solenoid_alignment -> optimize_laser_steering
    schottky       : run_automatic_schottky_scan -> optimize_schottky
    emittance_opt  : optimize_injector_emittance -> minimize_injector_emittance
    beam_steering  : run_automatic_alignment     -> optimize_alignment
    tcav_phasing   : run_automatic_tcav_phasing  -> tcav_phasing
    energy_spread  : optimize_energy_spread      -> minimize_energy_spread
    6d_diagnostic  : run_automatic_6d_measurement (unchanged)

Two cross-cutting behaviors of the main routines, handled here:
  * `dump_location` is now the Xopt dump FILE path (not a directory); each
    stage builds the timestamped filename itself.
  * routines source the emittance config from PR10571.yaml (we ship PR* copies
    of the PROF* configs whose internal screen.name still targets the current
    PROF* device — the PROF->PR *device* rename is deferred to the
    facet-resources/badger-resources reconciliation).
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


def _install_get_local_region_shim() -> None:
    """Bridge `get_local_region` into `xopt.vocs` for autonomous-control main.

    main's `alignment_opt_es` does `from xopt.vocs import get_local_region` and
    calls it as `(vocs, center_point, fraction)` — that layout/signature only
    exists in an unreleased xopt. Released xopt (3.0.1/3.1.1/3.1.2) keeps the
    function in `xopt.utils` with the OPPOSITE arg order
    `(center_point, vocs, fraction)`. Inject a correctly-ordered alias into
    `xopt.vocs` BEFORE the beam_steering module is imported (the import binds
    the name). Idempotent, and a no-op once a future xopt re-adds it to
    `xopt.vocs`.
    """
    import xopt.vocs as _xv

    if not hasattr(_xv, "get_local_region"):
        from xopt.utils import get_local_region as _glr_utils  # (center_point, vocs, fraction)

        def get_local_region(vocs, center_point, fraction=0.1):
            return _glr_utils(center_point, vocs, fraction)

        _xv.get_local_region = get_local_region


def _xopt_best(X, metric_name: str | None = None) -> tuple[dict[str, float], float, Any]:
    """Extract best (inputs, scalar metric, row-label) from an Xopt instance.

    Also returns the selected DataFrame row label so callers can read OTHER
    columns (e.g. a constraint like min_joint_bmag) at the SAME point. The label
    is None when neither an objective nor metric_name yields a usable best (the
    metric is then NaN — e.g. BAX stages with no scalar objective).
    """
    if X is None or X.data is None or X.data.empty:
        return {}, float("nan"), None
    # Prefer xopt's constraint-aware select_best when there is an objective.
    # NB: select_best returns (index, value, params) — index/value are arrays,
    # indexed by DataFrame LABEL (use .loc, not .iloc).
    try:
        if X.vocs.n_objectives > 0:
            idx_arr, _val, _params = select_best(X.vocs, X.data)
            best_idx = idx_arr[0]
            obj_name = next(iter(X.vocs.objectives))
            best_metric = float(X.data.loc[best_idx, obj_name])
            inputs = {k: X.data.loc[best_idx, k] for k in X.vocs.variable_names if k in X.data}
            return inputs, best_metric, best_idx
    except Exception:
        pass
    if metric_name and metric_name in X.data:
        valid = X.data[metric_name].dropna()
        if not valid.empty:
            best_idx = valid.idxmin()
            inputs = X.data.loc[best_idx, X.vocs.variable_names].to_dict()
            return dict(inputs), float(X.data.loc[best_idx, metric_name]), best_idx
    last_idx = X.data.index[-1]
    last = X.data.loc[last_idx].to_dict()
    inputs = {k: last[k] for k in X.vocs.variable_names if k in last}
    return inputs, float("nan"), None


def _run_laser_steering(env, sd: Path, params: dict[str, Any]):
    from autonomous_control.facet.laser_steering import optimize_laser_steering

    # main treats dump_location as the Xopt dump FILE path; output artifacts
    # land in dirname(dump_location) == sd. Defaults below reproduce the old
    # hardcoded behavior (range(30), random_evaluate(2), 0.99/1.01 mirror &
    # 0.97/1.03 solenoid windows).
    dump_location = str(sd / f"solenoid_alignment_opt_{int(time.time())}.yaml")
    X = optimize_laser_steering(
        env,
        dump_location=dump_location,
        initial_random_evaluations=int(params.get("initial_random_evaluations", 2)),
        n_steps=int(params.get("n_steps", 30)),
        mirror_range_fraction=float(params.get("mirror_range_fraction", 0.01)),
        solenoid_range_fraction=float(params.get("solenoid_range_fraction", 0.03)),
    )
    inputs, metric, _ = _xopt_best(X)
    dump = next(sd.glob("solenoid_alignment_opt_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_schottky(env, sd: Path, params: dict[str, Any]):
    from autonomous_control.facet.auto_schottky import optimize_schottky

    # main hardcodes model_dir to rroussel's home; restore the BADGER_RESOURCES
    # path the local copy defaulted to. main passes dump_location straight to
    # Xopt(dump_file=...), so it must be a file path.
    config = dict(params.get("config") or {})
    config.setdefault("model_dir", os.path.join(os.environ["BADGER_RESOURCES"], "facet/aboed"))
    config.setdefault("visualize", False)  # headless env_worker: suppress plt.show()
    dump_file = sd / f"schottky_scan_data_{int(time.time())}.yaml"
    X = optimize_schottky(env, dump_location=str(dump_file), config=config)
    inputs, metric, _ = _xopt_best(X)
    dump = next(sd.glob("schottky_scan_data_*.yaml"), dump_file if dump_file.exists() else None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_emittance_opt(env, sd: Path, params: dict[str, Any]):
    from autonomous_control.facet.emittance_opt import minimize_injector_emittance

    # `variables` is now a required arg (VOCS is built from it). Default
    # reproduces the old hardcoded SOLN/QUAD VOCS. n_steps/min_joint_bmag also
    # match the old hardcoded values.
    variables = params.get("variables") or {
        "SOLN:IN10:121:BCTRL": [0.390, 0.41],
        "QUAD:IN10:121:BCTRL": [-0.008, 0.0085],
        "QUAD:IN10:122:BCTRL": [-0.008, 0.0085],
    }
    dump = sd / f"5d_emittance_opt_{int(time.time())}.yaml"
    X = minimize_injector_emittance(
        env,
        variables,
        dump_location=str(dump),
        n_steps=int(params.get("n_steps", 3)),
        min_joint_bmag_constraint=float(params.get("min_joint_bmag_constraint", 1.5)),
    )
    inputs, metric, best_row = _xopt_best(X, metric_name="emittance_mean")
    dump_path = next(sd.glob("5d_emittance_opt_*.yaml"), dump if dump.exists() else None)
    extras = {"n_evals": len(X.data) if X is not None else 0}
    # Surface min_joint_bmag at the SAME (constraint-aware) row select_best chose,
    # so the reported emittance + bmag describe one point. Fall back to the
    # unconstrained emittance-min row only if no best row was selected.
    try:
        if X is not None and "min_joint_bmag" in X.data:
            row = best_row if best_row is not None else X.data["emittance_mean"].dropna().idxmin()
            extras["min_joint_bmag"] = float(X.data.loc[row, "min_joint_bmag"])
    except Exception:
        pass
    return inputs, metric, dump_path, extras


def _run_beam_steering(env, sd: Path, params: dict[str, Any]):
    # xopt 3.1.2 provides get_local_region natively in xopt.vocs (correct arg
    # order), so this is a no-op here; it stays as a defensive fallback for older
    # xopt where the function lived in xopt.utils.
    _install_get_local_region_shim()
    from autonomous_control.facet.alignment_opt_es import optimize_alignment

    # screen key renamed PROF571 -> PR10571 (main's alignment_pvs has no PROF571).
    screen = params.get("to_screen_name", "PR10571")
    dump = sd / f"beam_steering_{screen}.yaml"  # main uses dump_location as a file path
    X = optimize_alignment(
        env,
        dump_location=str(dump),
        to_screen_name=screen,
        n_steps=int(params.get("n_steps", 100)),
        target_value=float(params.get("target_value", 1.0)),
        region_fraction=float(params.get("region_fraction", 0.15)),
    )
    inputs, metric, _ = _xopt_best(X, metric_name="norm")
    dump_path = dump if dump.exists() else None
    return inputs, metric, dump_path, {"n_evals": len(X.data) if X is not None else 0}


def _run_tcav_phasing(env, sd: Path, params: dict[str, Any]):
    from autonomous_control.facet.tcav_phasing import tcav_phasing

    # main's default max_scan_range is [-10,10]; the FACET-II TCAV window is
    # [35,55] (was hardcoded in the old wrapper). tcav_on_amplitude=0.3 is main's
    # default (it drives the live TCAV amplitude during phasing — see flags).
    dump_file = sd / f"tcav_phasing_{int(time.time())}.yaml"
    X = tcav_phasing(
        env,
        dump_location=str(dump_file),
        max_scan_range=params.get("max_scan_range", [35.0, 55.0]),
        tcav_on_amplitude=float(params.get("tcav_on_amplitude", 0.3)),
        n_iterations=int(params.get("n_iterations", 10)),
    )
    inputs, metric, _ = _xopt_best(X, metric_name="offset")
    dump = next(sd.glob("tcav_phasing_*.yaml"), None)
    return inputs, metric, dump, {"n_evals": len(X.data) if X is not None else 0}


def _run_energy_spread(env, sd: Path, params: dict[str, Any]):
    from autonomous_control.facet.e_spread_opt import minimize_energy_spread

    # PROF->PR rename done: main's default measurement_screen "PR10711" now matches
    # env.screens, so no override is needed — pass caller config through unchanged.
    config = params.get("config")
    dump_path = sd / f"energy_spread_minimization_{int(time.time())}.yaml"
    X = minimize_energy_spread(env, dump_location=str(dump_path), config=config)
    inputs, metric, _ = _xopt_best(X, metric_name="rms_x")
    dump = dump_path if dump_path.exists() else next(
        sd.glob("energy_spread_minimization_*.yaml"), None
    )
    extras = {"n_evals": len(X.data) if X is not None else 0}
    # Surface initial rms_x for relative-improvement verifiers
    try:
        if X is not None and "rms_x" in X.data and not X.data["rms_x"].empty:
            extras["initial_rms_x"] = float(X.data["rms_x"].iloc[0])
    except Exception:
        pass
    return inputs, metric, dump, extras


def _run_6d_diagnostic(env, sd: Path, params: dict[str, Any]):
    # env.screens exposes PR10571/PR10711 (PROF->PR rename done). Upstream auto_6d
    # now uses PR10571/PR10711 natively (the earlier PROF10571 mismatch was fixed in
    # autonomous-control 2d870a6), so it resolves against our env. Standalone
    # diagnostic, not part of the 6-stage auto-tune sequence.
    from autonomous_control.facet.auto_6d import run_automatic_6d_measurement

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

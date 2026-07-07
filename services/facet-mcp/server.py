"""
FACET-MCP — autonomous FACET-II injector tuning over MCP.

Wraps the 6-stage bring-up workflow (laser steering → schottky →
emittance → beam steering → tcav phasing → energy spread) as MCP
tools that the /auto-tune-facet skill drives sequentially.

Architecture
------------
Each campaign owns one long-lived `env_worker` subprocess (separate
Python interpreter, .venv) that holds a single Badger
`Environment(interface=Interface())`. The MCP tools talk to the
worker via a JSON-line FIFO + on-disk result files. State on disk
means an MCP server restart doesn't lose a running campaign.

Required env vars (set by Otter/launch_acr.sh on ACR):
  BADGER_RESOURCES   → mirrored rroussel tree under AgenticOpt/facet-resources
  FACET_VENV_PY      → AgenticOpt/.venv/bin/python
  OTTER_ROOT         → AgenticOpt/Otter
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from campaign import (
    start_campaign as _start_campaign,
    stop_campaign as _stop_campaign,
    campaign_status as _campaign_status,
    send_stage_command as _send_stage_command,
)
from verifier import verify_stage as _verify_stage
from runner_bridge import (
    run_facet_yaml as _run_facet_yaml,
    poll_facet_yaml as _poll_facet_yaml,
    verify_facet_yaml as _verify_facet_yaml,
    stop_facet_yaml as _stop_facet_yaml,
    check_facet_state as _check_facet_state,
)


mcp = FastMCP("facet-mcp")


# ── Lifecycle ─────────────────────────────────────────────────────────


@mcp.tool()
def start_facet_campaign(
    name: str,
    target_objectives: dict[str, float] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """
    Initialize a FACET autonomous-tuning campaign workspace and spawn
    its env_worker (long-lived Badger Environment).

    Args:
      name: free-form campaign label (e.g. 'morning-bringup-2026-05-15')
      target_objectives: optional per-stage absolute targets, e.g.
          {"emittance_mean": 1.2, "rms_x": 0.4}. Skill can pass these
          to verify_facet_stage as thresholds.
      notes: free-form notes saved in meta.json.

    Returns: {ok, campaign_id, pid, campaign_dir, fifo_path, worker_log}
    """
    return _start_campaign(name, target_objectives, notes)


@mcp.tool()
def stop_facet_campaign(campaign_id: str) -> dict[str, Any]:
    """
    SIGTERM the campaign's env_worker. Use at end-of-campaign or to
    abandon a stuck run. The workspace stays on disk for inspection.
    """
    return _stop_campaign(campaign_id)


@mcp.tool()
def facet_campaign_status(campaign_id: str) -> dict[str, Any]:
    """
    Report worker liveness + the list of stages run so far. Useful
    after an MCP server restart to reconnect to an in-flight campaign.
    """
    return _campaign_status(campaign_id)


# ── Stage runners (synchronous: block until the stage completes) ──────


@mcp.tool()
def run_facet_laser_steering(
    campaign_id: str,
    timeout_s: float = 600.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 1a — solenoid alignment (BAX, ~1 min nominal).

    Optimizes MIRR:LT10:770:M2_MOTR_H/V + SOLN:IN10:121:BCTRL to
    minimize the kick at BPMS:IN10:221.
    """
    return _send_stage_command(
        campaign_id, "laser_steering", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_schottky(
    campaign_id: str,
    timeout_s: float = 600.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 1b — Schottky scan (Amortized BOED, fixed eval count).

    Should run after laser_steering to settle the laser-RF timing.
    Sets OSC:LT10:20:FS_TGT_TIME based on the BOED-fit T0.

    overrides may include {'config': {'max_measure': N, 'visualize': bool, ...}}.
    """
    return _send_stage_command(
        campaign_id, "schottky", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_emittance_opt(
    campaign_id: str,
    timeout_s: float = 900.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 2 — emittance optimization + matching (Bayesian, ~7.5 min).

    Optimizes SOLN:IN10:121, QUAD:IN10:121, QUAD:IN10:122 to MINIMIZE
    emittance_mean with constraint min_joint_bmag < 1.5 (matching).

    Reads emittance_measurement_configs/PR10571.yaml via BADGER_RESOURCES.
    """
    return _send_stage_command(
        campaign_id, "emittance_opt", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_beam_steering(
    campaign_id: str,
    timeout_s: float = 600.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 3 — downstream beam steering (Extremum-Seeking, ~3 min).

    Minimizes a weighted BPM-norm at PR10571 (default) by adjusting
    XCOR:IN10:* / YCOR:IN10:* / LI11:* correctors.

    overrides:
      to_screen_name (str, default 'PR10571')
      n_steps (int, default 100)
      target_value (float, default 1.0)
      region_fraction (float, default 0.15)
    """
    return _send_stage_command(
        campaign_id, "beam_steering", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_tcav_phasing(
    campaign_id: str,
    timeout_s: float = 300.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 4 — TCAV phasing (Bayesian). Allow several minutes: the routine
    incurs multiple ~10 s TCAV mode-change settles plus the initial scan.

    Minimizes BPM centroid offset relative to TCAV-off baseline.
    Constraint: transmission > min_transmission.
    """
    return _send_stage_command(
        campaign_id, "tcav_phasing", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_energy_spread(
    campaign_id: str,
    timeout_s: float = 300.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Stage 5 — energy-spread minimization (Bayesian, ~2 min).

    Optimizes KLYS:LI10:41:SFB_PDES to MINIMIZE rms_x at PR10711
    (the dispersive screen). Verifies the dipole BEND:IN10:661:BACT
    is in the correct state (0.125) before starting.
    """
    return _send_stage_command(
        campaign_id, "energy_spread", overrides or {}, timeout_s
    )


@mcp.tool()
def run_facet_6d_diagnostic(
    campaign_id: str,
    timeout_s: float = 2400.0,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Optional — full 6D phase-space measurement (~30 min; timeout has headroom).

    Quad scans on PR10571 and PR10711 with TCAV both off and on.
    Use as a post-tune diagnostic to confirm the final beam.
    """
    return _send_stage_command(
        campaign_id, "6d_diagnostic", overrides or {}, timeout_s
    )


# ── Verification + inspection ─────────────────────────────────────────


@mcp.tool()
def verify_facet_stage(
    stage_dir: str,
    stage_name: str,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Apply the stage-specific success criterion against the result.json
    sitting in stage_dir (returned by run_facet_* tools).

    Default thresholds per stage:
      laser_steering: min_n_evals=30, finite best_metric
      schottky:       always pass after clean completion
      emittance_opt:  emittance_mean < 1.5  AND  min_joint_bmag < 1.5
      beam_steering:  norm < 1.0
      tcav_phasing:   offset < 1e-2
      energy_spread:  rms_x < target_rms_x   OR
                      relative reduction ≥ 30%

    Pass `thresholds` to relax/tighten for a retry, e.g.
        thresholds={'target_emittance': 1.2}
        thresholds={'target_norm': 0.5}
    """
    return _verify_stage(Path(stage_dir), stage_name, thresholds)


@mcp.tool()
def inspect_facet_dump(
    stage_dir: str,
    max_iterations: int = 40,
) -> dict[str, Any]:
    """
    Peek at the Xopt dump in a stage_dir — returns the routine VOCS
    plus the last `max_iterations` evaluation rows. Use to diagnose
    failures (was the optimizer stuck? did it hit a boundary? …).
    """
    sd = Path(stage_dir)
    if not sd.is_dir():
        return {"ok": False, "error": f"stage_dir not found: {stage_dir}"}

    # Locate the dump file (each stage names its own; just pick the
    # first .yaml that isn't a routine/command file).
    candidates = sorted(
        p for p in sd.glob("*.yaml")
        if p.name not in ("routine.yaml", "command.json")
    )
    if not candidates:
        return {"ok": False, "error": f"no Xopt dump found in {stage_dir}"}
    dump_path = candidates[0]

    try:
        import yaml
        data = yaml.safe_load(dump_path.read_text()) or {}
    except Exception as exc:
        return {"ok": False, "error": f"failed to read dump: {exc}"}

    vocs = data.get("vocs", {})
    # Xopt's dump embeds `data` as a list-of-dicts row record (or as a
    # csv-ish blob depending on version). Best-effort: surface raw and
    # let the caller eyeball it.
    rows = data.get("data") or []
    if isinstance(rows, list) and len(rows) > max_iterations:
        rows = rows[-max_iterations:]
    return {
        "ok": True,
        "dump_path": str(dump_path),
        "vocs": vocs,
        "tail_rows": rows,
        "n_total_rows": (len(data.get("data") or []) if isinstance(data.get("data"), list) else None),
    }


@mcp.tool()
def poll_facet_stage(
    stage_dir: str,
    since_index: int = 0,
) -> dict[str, Any]:
    """
    Tail a stage's live.jsonl. Returns rows with index ≥ since_index.
    The env_worker writes per-evaluation rows into live.jsonl (one
    JSON object per line). Useful for live progress while a slow
    stage (emittance, 6d) is running.
    """
    sd = Path(stage_dir)
    live = sd / "live.jsonl"
    if not live.is_file():
        return {"ok": True, "stage_dir": str(sd), "rows": [], "n_total": 0}
    rows: list[dict[str, Any]] = []
    import json as _json
    total = 0
    with open(live) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = _json.loads(line)
            except Exception:
                continue
            total += 1
            if int(row.get("iteration", total - 1)) >= since_index:
                rows.append(row)
    done = (sd / "done.flag").is_file()
    return {
        "ok": True,
        "stage_dir": str(sd),
        "done": done,
        "n_total": total,
        "rows": rows,
    }


# ── v2: unified-entrance YAML driver (the skill composes the YAML) ────


@mcp.tool()
def run_facet_yaml(
    workflow: Any,
    dump_location: str = "",
    name: str = "",
    reset_env_after: bool = False,
) -> dict[str, Any]:
    """
    Run one composed auto-tune workflow via the UNIFIED ENTRANCE
    (`python -m autonomous_control.facet.runner`), inheriting its xopt logging +
    combined dump. The skill composes `workflow` as an AGENT.md step list (a bare
    list of `{type, <flat params>}`; a v2-style {steps, params, verify, ...} dict
    is also accepted and normalized to that). All artifacts — the runner log
    `automatic_workflow_*.log`, the combined dump `automatic_workflow_xopt_*.yaml`,
    and the composed `workflow.yaml` — land in `dump_location` (a subfolder under
    the cwd, or any path you pass; defaults to `<cwd>/facet_runs/<name>-<ts>`).

    Runs in the background. Returns {ok, dump_location (the handle), pid, n_steps,
    workflow}. Stream with poll_facet_yaml; verify with verify_facet_yaml.
    """
    return _run_facet_yaml(workflow, dump_location or None, name, reset_env_after)


@mcp.tool()
def poll_facet_yaml(dump_location: str, since_line: int = 0) -> dict[str, Any]:
    """
    Tail a run started by run_facet_yaml: new runner-log lines (index ≥ since_line),
    `running`/`done`, `exit_code`/`succeeded`, and the combined `xopt_dump` path
    once available. Pass the returned `next_line` back to keep tailing.
    """
    return _poll_facet_yaml(dump_location, since_line)


@mcp.tool()
def verify_facet_yaml(
    dump_location: str,
    step_type: str,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Verify a finished phase from the runner's combined xopt dump. Extracts the
    feasible-best metric for `step_type` (constraint-aware via select_best) and
    applies the existing stage verifier. Returns {verdict, metrics}. `metrics`
    (objective, best_metric, n_evals, best_row, best_inputs) is ALWAYS returned so
    you can judge even where the codified verifier is inconclusive. `step_type` is
    the AGENT.md name (optimize_laser_steering, minimize_injector_emittance, …);
    `thresholds` overrides the verifier bars (e.g. {target_emittance: 1.8}).
    """
    return _verify_facet_yaml(dump_location, step_type, thresholds)


@mcp.tool()
def stop_facet_yaml(dump_location: str) -> dict[str, Any]:
    """
    SIGTERM a running phase's runner subprocess. NOTE: the unified entrance does
    NOT restore the beam on kill — surface that so the operator owns recovery.
    """
    return _stop_facet_yaml(dump_location)


@mcp.tool()
def check_facet_state(pvs: list[str] | None = None) -> dict[str, Any]:
    """
    Pre-check the machine (READ-ONLY): caget the given PVs (or a small default set)
    and return their values + which are disconnected. Pass the PVs relevant to the
    phase you're about to run. Never writes.
    """
    return _check_facet_state(pvs)


def main() -> None:
    # Suppress the FastMCP startup banner — Claude Code's MCP transport
    # is JSON-only over stdio and prints non-JSON banner as an error.
    mcp.run(show_banner=False)


if __name__ == "__main__":
    main()

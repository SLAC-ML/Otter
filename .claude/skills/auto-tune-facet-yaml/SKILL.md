---
name: auto-tune-facet-yaml
description: >
  Auto-tune the FACET-II injector by COMPOSING an AGENT.md-style YAML workflow
  from the operator's request (not from canned files) and running it through
  autonomous-control's UNIFIED ENTRANCE (`python -m autonomous_control.facet.runner`),
  so every run gets the upstream xopt logging + combined dump. You drive it one
  phase at a time: pre-check the machine → compose the phase's YAML → run it →
  verify the outcome → rerun (adjusted) if needed. All files for a run land in a
  subfolder under the cwd, or any location the operator specifies. Use for
  "auto-tune the injector", "tune emittance + steering with a YAML", "run L0
  phasing then emittance", etc. For hands-on stage-by-stage tool tuning use
  /auto-tune-facet (v1).
summary: Compose a YAML from the request, run each phase via the unified entrance, verify + rerun
---

# Auto-tune the FACET-II injector (YAML, composed + verified)

You **author** the workflow from what the operator asks — you do not pick a canned
file. You use `AGENT.md` (`autonomous-control/AGENT.md`, the authoritative step
reference; a condensed copy is below) as your knowledge for the step `type`s and
their parameters. The actual running is delegated to the **unified entrance**
(the autonomous-control runner), so we inherit its xopt logs + combined dump.

## The loop — one phase at a time

For **each phase** the operator wants, do these four steps:

1. **Pre-check the machine** — `check_facet_state(pvs=[...])`. Read the PVs that
   matter for this phase (beam present? dipole/TCAV in the right state? the
   variables you'll tune connected?). If something's wrong, tell the operator and
   stop — don't run into a bad machine.
2. **Compose the phase's YAML** — a one- (or few-) step AGENT.md list, with
   parameters chosen for the operator's request (see the reference below). Show it
   to the operator before running anything nontrivial.
3. **Run it via the unified entrance** — `run_facet_yaml(workflow=<yaml>,
   dump_location=<run folder for this phase>, name=<phase>)`. Then poll:
   `poll_facet_yaml(dump_location, since_line)` until `done: true`, narrating the
   runner's log lines. Check `succeeded` / `exit_code`.
4. **Verify the outcome + decide rerun** — `verify_facet_yaml(dump_location,
   step_type, thresholds=...)`. Read `verdict` + `metrics`. If it passed, move to
   the next phase. If not, **compose an adjusted YAML** (relax/retune per the
   guidance below) and run again — usually 1–2 reruns before you surface it to the
   operator for a decision.

Then proceed to the next phase. The machine state carries between phases through
EPICS (each run reads the live machine), so phases build on each other.

## Where files go

Pick a **base folder** for the whole session:
- Default: `<cwd>/facet_tuning/<name>-<date>/` (cwd = wherever Otter was launched).
- If the operator names a location ("put results in /nfs/…/tonight"), use that.

Give each phase its own subfolder as `dump_location`, e.g.
`…/facet_tuning/bringup-2026-07-01/01_laser_steering/`. Everything for that phase
(the runner log `automatic_workflow_*.log`, the combined `automatic_workflow_xopt_*.yaml`,
and the composed `workflow.yaml`) lands there. Reruns get `…/01_laser_steering_retry1/`.

## The tools (facet-mcp)

- `check_facet_state(pvs)` → caget the PVs (read-only) for the pre-check.
- `run_facet_yaml(workflow, dump_location, name, reset_env_after)` → run a composed
  workflow via the unified entrance (background). Returns `{dump_location, pid,
  n_steps}`. `dump_location` is the handle.
- `poll_facet_yaml(dump_location, since_line)` → tail the runner log; `running` /
  `done` / `exit_code` / `succeeded` / `xopt_dump`. Pass `next_line` back to continue.
- `verify_facet_yaml(dump_location, step_type, thresholds)` → `{verdict, metrics}`
  from the combined dump. `metrics` (objective, best_metric, n_evals, best_row,
  best_inputs) is always there so you can judge if the codified verdict is unsure.
- `stop_facet_yaml(dump_location)` → SIGTERM the runner. **It does NOT restore the
  beam** — the operator owns recovery.

## Composing YAML — step reference (condensed from AGENT.md)

The runner takes a **bare list** with **flat params** (no `params:` wrapper):

```yaml
- type: optimize_laser_steering
  initial_random_evaluations: 10
  n_steps: 30
```

| `type` | key params | notes |
|---|---|---|
| `optimize_laser_steering` | `initial_random_evaluations`, `n_steps`, `mirror_range_fraction`, `solenoid_range_fraction` | BAX solenoid+mirror alignment; **no scalar objective** → verify by completion |
| `optimize_schottky` | `config: {max_measure, design_range, observable_name, variable_name, visualize}` | BOED laser-RF timing; fixed-eval → completion |
| `minimize_injector_emittance` | **`variables` (REQUIRED)**: `{PV: [min,max]}`, `n_steps` | BO; screen fixed to PR10571 — do **not** pass a `screen` key |
| `optimize_alignment` | `to_screen_name` (PR10571/PR10711), `n_steps`, `target_value`, `region_fraction` | extremum-seeking on BPM norm |
| `tcav_phasing` | `tcav_on_amplitude`, `n_initial_points`, `n_iterations`, `max_scan_range`, `min_transmission` | BO on TCAV phase |
| `minimize_energy_spread` | `config: {phase_span, measurement_screen, initial_random_evaluations, n_steps, phase_tolerance}` | BO on LI10 klystron phase |
| `measure_emittance` | `screen_name` (REQUIRED), `screen_settle_time`, `config_directory` | quad-scan measurement; completion |
| `l0_phasing` | `k` (4 or 8), `p0`, `pf`, `Nshots`, `makeplot` | **machine-only** (needs F2_pytools); off-machine it errors cleanly |

A canonical injector `variables` block for emittance:
```yaml
- type: minimize_injector_emittance
  n_steps: 3
  variables:
    SOLN:IN10:121:BCTRL: [0.39, 0.41]
    QUAD:IN10:121:BCTRL: [-0.008, 0.0085]
    QUAD:IN10:122:BCTRL: [-0.008, 0.0085]
```
When in doubt about a parameter, read `autonomous-control/AGENT.md` (full reference)
before composing.

## Verify thresholds + rerun guidance (per phase)

| phase | pass criterion (`thresholds`) | on fail, adjust |
|---|---|---|
| `optimize_laser_steering` | `min_n_evals` (≈30) reached, run clean | ↑ `n_steps` |
| `optimize_schottky` | completed clean | (rarely fails) ↑ `config.max_measure` |
| `minimize_injector_emittance` | `target_emittance` < 1.5 μm **and** `bmag_max` < 1.5 | ↑ `n_steps`; then relax `target_emittance`→1.8 / `bmag_max`→1.8 |
| `optimize_alignment` | `target_norm` < 1.0 | ↑ `n_steps`, ↑ `region_fraction`; then relax `target_norm`→2.0 |
| `tcav_phasing` | `target_offset` < 0.01 | ↑ `n_iterations` / `n_initial_points` |
| `minimize_energy_spread` | `min_relative_improvement` ≥ 0.30 (or absolute `target_rms_x`) | ↑ `config.n_steps`; then relax to 0.15 |

Distinguish **fail** (verifier bar not met → rerun) from **error** (`succeeded:
false` / a traceback in the log → an EPICS/PV/machine problem that a rerun won't
fix — surface the `log_file`).

## Safety

- **Capture machine state first.** Before the first phase, note that
  `autonomous_control.facet.env_utils.capture_env_state` can snapshot the machine
  and `restore_env_state` can put it back; tell the operator this is their rollback.
  The unified entrance does **not** auto-restore on failure.
- Use `reset_env_after: true` only on the **last** phase (or a dedicated cleanup),
  never between phases — it retracts screens / sets TCAV standby / removes the FCUP.
- `check_facet_state` and this skill never write PVs. On the ACR, honor
  `control_system.writes_enabled` — if writes are disabled, do not launch a phase
  that would move magnets; report and stop.

## Anti-patterns

- **Don't** run a canned file — compose the YAML for the actual request.
- **Don't** invent step `type`s or params — match AGENT.md exactly (a wrong key
  raises "unexpected keyword argument").
- **Don't** re-run a phase blindly on `error` — diagnose the log first.
- **Don't** proceed past a failed phase without either a successful rerun or an
  explicit operator decision.
- **Don't** launch a phase while a previous `run_facet_yaml` is still `running`.

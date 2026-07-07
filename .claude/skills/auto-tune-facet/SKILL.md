---
name: auto-tune-facet
description: >
  End-to-end autonomous bring-up of the FACET-II injector beamline,
  running the 6 canonical stages in sequence (solenoid alignment →
  Schottky timing → emittance optimization + matching → beam steering
  → TCAV phasing → energy-spread minimization). Each stage's success
  is verified before moving on; failures trigger a retry with relaxed
  hyperparameters until the per-stage budget is exhausted. Use when
  the operator asks to "auto-tune the injector", "do the morning
  bring-up", "run the 6-stage sequence", or names any FACET stage
  explicitly.
summary: 6-stage autonomous FACET-II injector bring-up with per-stage verify + retry
---

# Auto-tune the FACET-II injector

Drive a complete injector bring-up: solenoid alignment, Schottky-scan
laser-RF timing, emittance optimization + matching, downstream beam
steering, TCAV phasing, and energy-spread minimization. Each stage
runs against a single long-lived Badger environment so the
`inj_emit.Environment(interface=Interface())` is created once and
reused across all stages.

## What the operator gets

Per stage:
- Per-evaluation streaming via `poll_facet_stage` (taps the live
  JSONL the worker tees out).
- A `result.json` summary with `best_inputs`, `best_metric`, and
  stage-specific `extras`.
- An automatic verification call (`verify_facet_stage`) with a
  default pass/fail criterion mixing absolute thresholds (norm,
  offset, rms_x) and physics-defined constraints (`min_joint_bmag`
  for matching quality).
- Up to 2 retries with relaxed hyperparameters before declaring the
  stage a failure and pausing for operator input.

## Inputs from the user

- **Campaign name** — free-form label for the workspace.
- **Per-stage target overrides** (optional) — dict that the skill
  passes to each stage's `verify_facet_stage(thresholds=...)`. For
  example: `{"emittance_opt": {"target_emittance": 1.2},
  "beam_steering": {"target_norm": 0.5}}`.
- **Skip-stage list** (optional) — names of stages to skip (e.g. the
  operator already ran emittance manually and wants to start at
  beam steering).
- **Max retries per stage** (optional, default 2).

If the user just says "auto-tune the injector" with no other args,
use sensible defaults: campaign name `<date>-bringup`, default
thresholds inside the verifiers, all 6 stages, max 2 retries.

## The fixed stage order

```
1. laser_steering   (~1 min)   solenoid + mirror alignment
2. schottky         (~1 min)   laser-RF T0 timing — REQUIRED after #1
3. emittance_opt    (~7.5 min) BO over SOLN + QUAD; matching constraint
4. beam_steering    (~3 min)   extremum-seeking on IN10/LI11 correctors
5. tcav_phasing     (~3 min)   BO over TCAV phase (settle + scan)
6. energy_spread    (~2 min)   BO over LI10:41 klystron phase
```

The Schottky scan is paired with stage 1 — it runs immediately
after the solenoid alignment and uses the freshly-aligned beam to
fit the laser-RF crossover (sets `OSC:LT10:20:FS_TGT_TIME`). Do not
skip schottky after running laser_steering unless the operator
explicitly says so.

## Procedure

### Step 1 — Start the campaign

```
start_facet_campaign(name="<date>-bringup", target_objectives=...)
```

Returns `{ok, campaign_id, pid, campaign_dir, worker_log}`. Save
the `campaign_id` — every subsequent tool call needs it. The
env_worker is spawned at this point; the Badger `Environment`
itself is lazily instantiated on the first stage call (so a clean
import error surfaces in that stage's `result.json` rather than
silently breaking the campaign at startup).

The workspace lives at `_agent_data/auto_facet/<campaign_id>/`.

### Step 2 — For each stage, run + verify + (maybe) retry

```python
stages = [
    ("laser_steering", run_facet_laser_steering, {}),
    ("schottky",       run_facet_schottky,       {}),
    ("emittance_opt",  run_facet_emittance_opt,  {}),
    ("beam_steering",  run_facet_beam_steering,  {}),
    ("tcav_phasing",   run_facet_tcav_phasing,   {}),
    ("energy_spread",  run_facet_energy_spread,  {}),
]

for stage_name, run_tool, _ in stages:
    if stage_name in skip_list:
        continue

    # TWO SEPARATE channels — do NOT conflate them:
    #   overrides  -> run_facet_<stage>(overrides=...)  : ROUTINE knobs
    #                 (n_steps, config.max_measure, region_fraction, variables…)
    #   thresholds -> verify_facet_stage(thresholds=...): VERIFIER pass/fail bars
    #                 (target_emittance, bmag_max, target_norm,
    #                  min_relative_improvement…)
    # A relaxed THRESHOLD sent through `overrides` has NO effect (and vice-versa).
    overrides = {}
    thresholds = dict(user_overrides.get(stage_name) or {})

    attempt = 0
    while attempt <= max_retries:
        result = run_tool(campaign_id, overrides=overrides)           # RUN (routine knobs)
        if not result["ok"]:
            # HARD error (worker died, timeout, unhandled exception, or
            # env-init failure) — do NOT retry; report + stop (see worker_log).
            report_failure(result); break

        verdict = verify_facet_stage(
            stage_dir=result["stage_dir"],
            stage_name=stage_name,
            thresholds=thresholds,                                    # VERIFY (relaxable)
        )

        if verdict["ok"]:
            record_pass(stage_name, verdict); break

        attempt += 1
        if attempt > max_retries:
            report_persistent_failure(stage_name, verdict)
            ask_user_what_to_do()
            break

        # RETRY: relax() returns updates for BOTH channels. Route routine knobs
        # into `overrides` and verifier bars into `thresholds`.
        overrides, thresholds = relax(stage_name, overrides, thresholds, verdict)
        # tell the operator which knob you're changing and why
```

### Step 3 — Live monitoring during a slow stage

`run_facet_<stage>` is **synchronous**: it returns when the worker
has finished. For long stages (emittance ≈ 7.5 min, 6d ≈ 30 min),
spawn the tool call but DO NOT await its result before showing
progress — instead, while it runs, the operator may want
intermediate visibility. Use:

```
poll_facet_stage(stage_dir=<from previous start>, since_index=...)
```

to stream new rows from `live.jsonl` as they appear. Tell the
operator the running n_total + the running best_metric every few
polls.

### Step 4 — Finalize

```
stop_facet_campaign(campaign_id)
```

Sends SIGTERM to the env_worker. Use this AT END OF CAMPAIGN or to
abandon. The workspace stays on disk for inspection.

Then summarize for the operator:
- Per stage: pass/fail, attempts, final metric, dump path.
- The starting and final beam state (operator can pull these from
  the per-stage result.json `best_inputs`).
- Any stages that didn't pass — flagged for follow-up.

## Retry strategy by stage

When verification fails, relax the stage before the next attempt — routing
each knob to the RIGHT channel: **routine hyperparameters → `overrides`** (the
`run_facet_<stage>` call), **verifier pass/fail bars → `thresholds`** (the
`verify_facet_stage` call). A threshold relaxed via `overrides` does nothing.
Suggested adjustments (the skill's judgment, not the tools' hardcoded behavior):

| Stage | First retry | Second retry |
|---|---|---|
| `laser_steering` | `overrides`: bump `n_steps` 30 → 50 | report to user |
| `schottky` | `overrides`: bump `config.max_measure` 100 → 150 | report — BOED, more samples ⇒ tighter posterior |
| `emittance_opt` | `thresholds`: relax `target_emittance` → 1.8 | also `thresholds`: relax `bmag_max` → 1.8 |
| `beam_steering` | `overrides`: bump `n_steps` 100 → 200; `thresholds`: relax `target_norm` 1.0 → 2.0 | `overrides`: widen `region_fraction` 0.15 → 0.25 |
| `tcav_phasing` | `overrides`: bump `n_iterations` 10 → 20 | report to user |
| `energy_spread` | `overrides`: bump `config.n_steps` 5 → 10 | `thresholds`: relax `min_relative_improvement` 0.3 → 0.15 |

Note: `target_norm` (verifier) is the pass/fail bar for beam_steering — relax
*that*, not the routine's internal `target_value` early-exit knob.

**Always tell the operator** which knob you're bumping and why
before launching the retry — verification failure is signal, not
noise.

## Anti-patterns

- **NEVER** call `run_facet_<stage>` without an active campaign.
  Each stage needs `campaign_id` from `start_facet_campaign`.
- **NEVER** skip `schottky` immediately after `laser_steering`
  without explicit operator approval — the schottky scan is what
  sets the laser-RF timing for the freshly-aligned beam.
- **NEVER** retry a stage 3+ times silently. After 2 retries
  without passing, stop and surface to the operator.
- **NEVER** instantiate the Environment yourself in tool calls —
  the env_worker owns it. If a stage's `result.json` has
  `"environment init failed"`, surface the worker_log path to the
  operator and stop (no retry will fix EPICS connectivity or
  missing PVs).
- **NEVER** ignore `min_joint_bmag` for emittance — a low
  `emittance_mean` with high bmag is poorly matched and useless.
  The default verifier requires both.
- **DO NOT** SIGTERM the worker between stages just because one
  stage failed. The worker holds the Environment alive across
  stages; killing it costs a re-import + EPICS reconnect on the
  next campaign start.

## Operator transparency

After each stage:
- Report pass/fail.
- Quote the verifier's `reason` field — it's already a one-liner
  formatted for humans (e.g. *"emittance 1.42 < 1.5 AND bmag 1.31
  < 1.5"*).
- For failures, surface the `stage_dir` path so the operator can
  inspect `result.json` and the Xopt dump directly.

At end of campaign, present a compact table:

```
Stage              | Pass | Attempts | Final metric
─────────────────────────────────────────────────────
laser_steering    |  ✓   |    1     |  — (completion; BAX, no scalar metric)
schottky          |  ✓   |    1     |  — (completion; T0 applied to FS_TGT_TIME)
emittance_opt     |  ✓   |    2     |  1.31 μm  (bmag 1.18)
beam_steering     |  ✓   |    1     |  0.78
tcav_phasing      |  ✗   |    3     |  offset 0.045  ← please review
energy_spread     |  —   |    —     |  (skipped — preceding stage failed)
```

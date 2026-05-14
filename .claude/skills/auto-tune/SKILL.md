---
name: auto-tune
description: >
  Multi-stage autonomous optimization campaign. Given a target objective
  (e.g. "HXR FEL pulse intensity"), rank historical knobs by impact,
  propose routines for each knob subset, run them in Badger GUI, monitor
  live evaluations, decide convergence, retry with widened ranges if
  knobs hit boundaries, and chain stages until the objective hits target
  or the eval budget is exhausted.
summary: Autonomous sequential tuning of one objective with knob-impact ranking and per-stage re-centering
---

# Auto-tune campaign

Drive a complete tuning session: rank knobs, plan stages, propose+run+monitor
each stage, retry with widened ranges if any knob hit its boundary, move to
the next knob set, stop when budget is gone or target met.

The Badger GUI stays alive across the whole campaign — only one window
opens (round 1). For each subsequent round/stage, Otter rewrites the
campaign's `current.yaml`; Badger's file watcher detects the change,
stops the previous routine, loads + auto-starts the new one in the
same window.

## Inputs from the user

- Target objective name (e.g. `hxr_pulse_intensity_p80`).
- Total eval budget for the campaign (default 200).
- Per-stage eval budget (default 50).
- Optional target value (stop when objective ≥ this for MAXIMIZE).

## Procedure

### Step 1 — Start the campaign

```
start_campaign(objective, total_budget=200, stage_budget=50, target_objective=...)
```

Returns `meta` including `campaign_id`. Save it — every subsequent tool
call needs it. The campaign's workspace lives at
`_agent_data/auto_tune/<campaign_id>/` — meta.json, current.yaml,
live.jsonl, handle.json.

### Step 2 — Rank knobs and plan stages

```
rank_knobs_by_impact(objective, beamline=..., env=..., top_k=20)
```

Returns knobs ordered by historical impact, each with `n_runs` and a
suggested median range. Group them into **stages** (each stage = a knob
subset to tune together):

- **Stage 1**: top 3–5 highest-impact knobs.
- **Stage 2**: next 3–5.
- ... (continue until knobs become low-impact or n_runs gets too small).

Adjust based on physics intuition — knobs that are physically coupled
should go in the same stage even if their scores differ. Show the
planned stages to the user before running.

### Step 3 — Stage loop

For each stage:

```
remaining_stage_budget = stage_budget
round_index = 1
seed_point = None  (round 1 has no previous best)
```

#### Round loop (inside one stage):

##### 3a. Build the routine

- **Variables**: this stage's knob subset. Range:
  - Round 1: from `load_environment_bounds(env)` (env soft bounds) ∩
    `read_live_machine` (DRVL/DRVH) ∩ rank_knobs' suggested_range —
    pick the tightest sensible.
  - Round k > 1: use `check_knob_boundaries` output's `suggested_range`
    for knobs that hit a boundary in round k−1; keep round k−1 ranges
    for knobs that didn't.
- **Initial points**: round 1 — let Badger generate; round k > 1 — seed
  one initial point equal to round k−1's `get_best_point` vars. This
  ensures the optimizer never regresses from the previous best.
- **Generator**: copy from the most successful historical run (use
  `extract_run_recipe(<top archive run path>)`'s `generator` field).
- **Constraints**: copy from the same historical recipe (see the
  `propose-routine` skill's "Adding constraints" section for shape).
- **max_evaluations on this round**: set to ≤ `remaining_stage_budget`.
  Build via `save_routine_draft(routine_dict)` — confirm the agent's
  routine validates and the YAML appears under
  `_agent_data/proposed_routines/`.

##### 3b. Launch / swap the routine

```
run_routine_live(routine_path, campaign_id)
```

Round 1 spawns the Badger GUI. Round 2+ atomically swaps the routine
in the existing GUI (no flicker, no new window).

Returns `{pid, current_routine, live_log, spawned_now, round_index}`.

##### 3c. Monitor

Loop, polling every ~10 seconds:

```
since = 0
while True:
    p = poll_run(campaign_id, since_iter=since)
    since = p["n_total"]   # next poll only reads newer rows

    # Stop conditions (any one fires):
    # 1. Patience: evals_since_best ≥ 15 for BO, ≥ 8 for simplex.
    # 2. Round eval cap reached: n_total ≥ max_evaluations.
    # 3. Stage budget exhausted: n_total ≥ remaining_stage_budget.
    # 4. Objective target met: p["best"][objective] meets target.
    # 5. Status changed to "stopped" or "errored" externally
    #    (e.g. user clicked stop in GUI).
    if any_stop_condition: break

    sleep ~10s
```

Use `p["new_rows"]` to track trends — improving, oscillating, plateaued.
Report progress to the user mid-stream when something interesting
happens (new best, clear plateau).

##### 3d. Stop the round and decide retry

```
control_run(campaign_id, action="stop")   # SIGTERM Badger; auto-archives
refresh_archive(force=True)                # picks up the new archive YAML
best = get_best_point(campaign_id)
boundaries = check_knob_boundaries(campaign_id, tolerance=0.05)
remaining_stage_budget -= n_evals_this_round
```

Branch:
- **If `boundaries["any_at_boundary"]` AND `remaining_stage_budget > 5`**:
  retry this stage with another round, using `suggested_range` from
  the boundary check for the offending knobs. Seed initial point from
  `best`. Increment `round_index`. GOTO 3a.
- **Else**: this stage is done. Record `best` as the stage's outcome.
  Move to the next stage.

### Step 4 — Campaign-wide stop conditions

Exit the stage loop when any of:
- All planned stages done.
- `best_objective` for the campaign meets `target_objective`.
- Total eval budget exhausted across stages.
- User intervenes (says stop).

### Step 5 — Final report

Summarize for the user:
- Best objective achieved vs. starting value (% improvement).
- For each stage: knob set, # rounds, # evals, ΔObjective.
- Final routine YAML path (the last `current.yaml`).
- Any knobs still flagged at-boundary at campaign end (suggests future
  work).

The machine is left in whatever state Badger's last evaluation chose.
**Do NOT** automatically snap back to the campaign best — that's a
write the operator may or may not want. Tell the user the best-point
PV values and let them decide whether to apply.

## Conventions

- **One campaign per Badger GUI**. If a campaign is active and the user
  asks to "tune something else", offer to stop the current one first.
- **Always seed from previous best** (round 2+). Never regress.
- **`max_evaluations`** on each round's routine should be modest — 20-30
  for BO, smaller for simplex. The stage budget caps total across rounds.
- **`refresh_archive(force=True)` after every `control_run("stop")`** so
  the just-completed run is searchable for the next round's recipe lookup.

## Anti-patterns

- **DON'T** call `run_routine_live` with a fresh `routine_path` that
  isn't this campaign's. Each campaign owns one Badger window; mixing
  routines from outside the campaign breaks the file-watcher swap.
- **DON'T** kill Badger via `Bash` or `kill <pid>`. Use
  `control_run(campaign_id, "stop")` — it sends SIGTERM gracefully so
  the optimizer archives its data.
- **DON'T** propose a round-k routine without first calling
  `get_best_point` and `check_knob_boundaries` from round k−1. The
  whole point of the round-loop is to learn from the previous round.
- **DON'T** ignore stage budget. Track `remaining_stage_budget` and
  reduce each round's `max_evaluations` accordingly — otherwise one
  greedy round can monopolize the stage budget.
- **DON'T** report objective values without checking `is_optimal` — a
  recent evaluation might not be the best one. `get_best_point` already
  handles that; use it.

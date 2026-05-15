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

**Before constructing the routine dict, you MUST have these inputs:**

- The best-performing historical routine's recipe — call
  `extract_run_recipe(<top archive run path>)`. This gives you the env
  name + env params (incl. site-specific values like `loss_pv` for
  `lcls_ii`), the generator config, and the constraint shape that
  actually worked.
- The env's observable + soft-bound info — call
  `load_environment_bounds(env_name)`. This tells you which constraint
  names are observable-backed (Pattern A) vs. raw-PV-only (Pattern B).

NEVER invent env param values (`loss_pv`, `event_code`, ...) — always
copy them from the historical recipe. NEVER invent observable names
not in `load_environment_bounds(...)["observables"]`.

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
- **Constraints**: copy from the same historical recipe. **Read this
  inline section carefully — getting constraints wrong is the #1 cause
  of "constraint XXX is not in the list" Badger errors.**

  **Constraint shape**: `vocs.constraints[<name>] = [COMPARATOR, threshold]` —
  a 2-element LIST (not a dict, not a string). Comparator is
  `LESS_THAN` or `GREATER_THAN`.

  **Constraint NAME resolution** — two patterns, pick the right one:

  *Pattern A (RECOMMENDED for `beam_loss`):* the name is an **observable**
  declared by the env (NOT a raw PV). For `lcls_ii`, `beam_loss` is in
  the env's `observables` list. The actual PV the env reads for that
  observable is controlled by an env **param**, NOT the constraint
  name. For `lcls_ii` the relevant env param is `loss_pv`. Example:

  ```yaml
  environment:
    name: lcls_ii
    params:
      loss_pv: "LBLM:SPS:870:BS:I0_LOSS"   # the actual beam-loss PV
      # method, event_code, points, etc. as needed
  vocs:
    constraints:
      beam_loss:                            # ← observable name, NOT a PV
        - LESS_THAN
        - 100.0
  constraint_formulas:                      # mirror, even if empty
    beam_loss:
      formula: ""
      variable_mapping: {}
  critical_constraint_names:                # safety-critical → abort on violation
    - beam_loss
  ```

  *Pattern B (raw PV name):* only when the env does NOT expose the
  quantity as an observable. The constraint name is the raw PV; the
  env reads it directly. Still mirror in `constraint_formulas` with
  empty values.

  **Decision rule**: call `load_environment_bounds(env)` and read its
  `observables` field. If the quantity you want to constrain is in that
  list (e.g. `beam_loss` for `lcls_ii`), use Pattern A and set the
  matching env param. Otherwise use Pattern B (or skip the constraint).

  **Critical trap — `loss_pv` ≠ `beam_loss` observable**: some envs
  declare an env param like `loss_pv` *without* exposing `beam_loss` as
  an observable. Concrete example: `cu_hxr/lcls` (the copper HXR env)
  declares `loss_pv` in params but it's dead config — never read by
  the env — and `beam_loss` is NOT in its observables list. Pattern A
  silently fails to validate ("constraint XXX is not in the list").
  For such envs, either omit the loss constraint (matching the
  historical cu_hxr norm of `constraints: {}`) or use Pattern B with
  a raw PV name. The ONLY signal is `observables` — never infer
  observable availability from the presence of a param.

  **Anti-mistake**: putting the raw PV `LBLM:SPS:870:BS:I0_LOSS`
  directly under `vocs.constraints` for an `lcls_ii` env mixes the
  patterns and Badger will reject it with "constraint XXX is not in
  the list". Use the OBSERVABLE name + set `loss_pv` in
  `environment.params`.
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
control_run(campaign_id, action="stop")   # graceful stop; GUI STAYS OPEN
refresh_archive(force=True)                # picks up the new archive YAML
best = get_best_point(campaign_id)
boundaries = check_knob_boundaries(campaign_id, tolerance=0.05)
remaining_stage_budget -= n_evals_this_round
```

`action="stop"` writes a sentinel file the Badger GUI watches; the GUI
emits its own internal stop signal (same as the Stop button), letting
the optimization subprocess clean up normally and the GUI's UI flip to
"Stopped". The window stays open. The next `run_routine_live` then
swaps the new routine into the SAME window.

**Use `action="close"` ONLY at end-of-campaign** (or to abandon). That
SIGTERMs the GUI process and closes the window.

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
- **DON'T** kill Badger via `Bash` or `kill <pid>`. Between rounds use
  `control_run(campaign_id, "stop")` — the GUI window stays open.
  Only use `control_run(campaign_id, "close")` at end-of-campaign or
  to abandon, when you want the window gone.
- **DON'T** propose a round-k routine without first calling
  `get_best_point` and `check_knob_boundaries` from round k−1. The
  whole point of the round-loop is to learn from the previous round.
- **DON'T** ignore stage budget. Track `remaining_stage_budget` and
  reduce each round's `max_evaluations` accordingly — otherwise one
  greedy round can monopolize the stage budget.
- **DON'T** report objective values without checking `is_optimal` — a
  recent evaluation might not be the best one. `get_best_point` already
  handles that; use it.
- **DON'T** put raw beam-loss PVs (e.g. `LBLM:SPS:870:BS:I0_LOSS`)
  directly under `vocs.constraints` for an `lcls_ii` env. Use the
  observable name `beam_loss` in the constraint, and set the actual
  PV via `environment.params.loss_pv`. See step 3a "Constraints" for
  the full pattern. If Badger pops up "constraint XXX is not in the
  list" when the GUI loads, this is the cause 90% of the time.
- **DON'T** build the routine dict before calling both
  `extract_run_recipe(...)` (for env params + generator config) and
  `load_environment_bounds(env)` (for observable + soft-bound info).
  Without these the agent will guess env params and invent observable
  names — both lead to invalid routines.

---
name: propose-routine
description: >
  Draft a new Badger optimization routine YAML based on past runs and
  the current machine state. Use whenever the user asks to draft,
  propose, generate, suggest, or create a new routine, or when they say
  things like "make me a routine like X" or "set up an optimization for Y".
summary: Draft a Badger routine from past runs + live machine state
---

# Propose a Badger Routine

Walk through five steps to compose a fully-specified Badger routine YAML,
grounded in historical evidence and the live machine state. Use the
`badger-archive` MCP tools throughout.

---

## Step 1 — Find candidate runs

Call `search_runs` with keywords and filters drawn from the user's request.
Look for 2–5 runs that match the target environment, objective, or algorithm.

- If the first search returns nothing, relax the most restrictive filter
  (drop objective, then algorithm, then widen the time window) and retry
  **once**.
- If still empty, tell the user which filters returned no matches and ask
  for guidance — do not proceed without reference runs.

## Step 2 — Extract recipes

For each candidate run, call `extract_run_recipe(run_path)`.

This returns the run's VOCS (variables, objectives, constraints),
generator config, env config, and the **objective trend** (per-iteration
objective values only — NOT the full eval data). Use these to understand:

- Which knobs were used and their ranges
- Which algorithm and hyperparameters were chosen
- How the objective evolved (improving? plateauing? diverging?)

Surface a short per-run summary in the conversation so the user can see
what you're working from.

## Step 3 — Reason about the new routine

Using Claude's own reasoning (no tool calls needed here):

- **Knobs**: take the union of variables across candidate runs. If some runs
  had extra knobs, note which ones and why they might or might not be needed.
- **Generator**: default to the algorithm most used across candidates unless
  the user specified one. Copy hyperparameters from the best-performing run.
- **Initial points**: recommend `n_initial` based on the number of knobs
  (typically 2× to 3× the knob count for Bayesian methods, 1× for simplex).
- **Objective**: inherit from candidates; if they disagree on direction
  (MAXIMIZE vs MINIMIZE), flag the conflict.

Present your reasoning to the user before moving on.

## Step 4 — Examine the live machine

4a. Call `load_environment_bounds(env_name)` to get the env-file **soft
    bounds** — these are the conservative limits that operators set in the
    Badger environment plugin.

4b. Call `read_live_machine(knob_pv_names)` to get:
    - **Current values** — the machine's state right now
    - **Hardware drive limits** (.DRVL / .DRVH) — the hardware hard bounds
    - **source** — "live" (real EPICS read) or "mock" (gateway unreachable)

4c. Reconcile bounds for each knob:
    - `routine_min = max(env_soft_min, hardware_drvl)`
    - `routine_max = min(env_soft_max, hardware_drvh)`
    - If current value is outside the proposed range, flag it.
    - If a knob's env soft bound is empty `[]`, fall back to hardware bounds.

Present a per-knob table: `[knob, current, env_soft, hw_hard, proposed_range]`.

**If `source` is "mock"**, tell the user the machine wasn't reachable and
that proposed ranges are based on env-file bounds only — recommend the
operator verify them before running.

## Step 5 — Compose and confirm

Assemble the routine dict matching Badger's Routine schema:

```yaml
name: <descriptive name>
description: <one-line purpose>
environment:
  name: <env_name>
  params: { ... }      # from the reference run
generator:
  name: <algorithm>
  params: { ... }      # hyperparameters from step 3
vocs:
  variables:
    <pv>: [min, max]   # proposed ranges from step 4c
  objectives:
    <obj>: MINIMIZE     # or MAXIMIZE
  constraints: { ... }
initial_points: { ... }
initial_point_actions: [...]
tags: [otter-proposed]
```

Present a short summary (env, knobs, objective, generator, initial points,
proposed ranges) and **ask the user for approval** before saving.

On approval, call `save_routine_draft(routine_dict)`. Report the saved path.

---

## Anti-patterns

- **NEVER** load the full eval `data` dict — use `extract_run_recipe`
  which returns only the objective trend columns.
- **NEVER** propose a routine without a live machine read (step 4).
  If the read returns mock data, surface that clearly — let the user
  decide whether to proceed.
- **NEVER** bypass `save_routine_draft` — it validates via Badger's
  Pydantic model and sandbox-writes.
- **NEVER** fabricate knob PV names that weren't in the reference runs
  or the environment definition.
- **NEVER** set `control_system.type: epics` or other live-hardware
  settings in the routine. The draft is for operator review, not
  autonomous execution.

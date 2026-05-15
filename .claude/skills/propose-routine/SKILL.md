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

**Do NOT delegate to `logbook-search`, `logbook-deep-research`, or any
ARIEL-backed agent.** On ACR, e-logs and wikis aren't reachable from Otter
— those subagents time out. The `search_runs` MCP tool (over the Badger
archive) is the only evidence source for this skill.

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

4b. Call `read_live_machine(knob_pv_names)` to get per PV:
    - **`value`** — current machine state (float, or null on complete error)
    - **`drvl` / `drvh`** — hardware drive limits (.DRVL / .DRVH)
    - **`source`** — `"live"` (real EPICS read succeeded), `"mock"`
       (synthetic fallback — gateway unreachable or broadcast failed),
       or `"error"` (couldn't read at all)

    **Always check the `source` field to decide trust.** Do NOT guess
    from the values themselves — real PV values can look uniform
    (e.g. many magnets at the same setpoint) or "too clean" for
    perfectly legitimate reasons. `source: "live"` means the value
    came from a real `caget` — treat it as authoritative. `source:
    "mock"` means the value was fabricated within soft bounds (or
    random in [-10, 10] when bounds were empty) — surface that to the
    user and fall back to relative-to-current mode in the routine.

4c. Reconcile bounds for each knob:
    - `routine_min = max(env_soft_min, hardware_drvl)`
    - `routine_max = min(env_soft_max, hardware_drvh)`
    - If current value is outside the proposed range, flag it.
    - If a knob's env soft bound is empty `[]`, fall back to hardware bounds.

Present a per-knob table: `[knob, current, env_soft, hw_hard, proposed_range]`.

**If `source` is "mock"**, tell the user the machine wasn't reachable and
that proposed ranges are based on env-file bounds only — recommend the
operator verify them before running.

## Step 5 — Compose, confirm, save

Assemble the routine dict matching Badger's Routine schema. **Key shape
rules**:
- `environment` takes a nested `params: {...}` dict, but xopt Generators
  do NOT — all generator fields go at the top level. A common mistake
  is mirroring `environment.params` for the generator and getting a
  Pydantic `extra_forbidden` error.
- **`vocs.constraints` values are 2-element lists**, not dicts or
  strings: `<name>: [COMPARATOR, threshold]`. See the "Adding
  constraints" section below for the exact wiring.

```yaml
name: <descriptive name>
description: <one-line purpose>

environment:
  name: <env_name>
  params: { ... }               # env-specific params ARE nested here

generator:                      # xopt generator fields flat at top level
  name: expected_improvement    # no `params:` wrapper
  n_candidates: 1
  n_monte_carlo_samples: 128
  # other generator-specific fields at this level

vocs:
  variables:
    <pv>: [min, max]            # proposed ranges from step 4c
  objectives:
    <obj>: MINIMIZE             # or MAXIMIZE
  constraints: { ... }

initial_points: { ... }
initial_point_actions: [...]
tags: [otter-proposed]
```

If `save_routine_draft` returns a Pydantic `extra_forbidden` error
mentioning `params`, you likely nested generator fields under
`generator.params`. The tool will auto-flatten that and retry, but it's
cleaner to emit the right shape first.

### Adding constraints (e.g., beam loss for HXR/SXR FEL tuning)

Constraints in Badger use this exact shape:

```yaml
vocs:
  constraints:
    <constraint_name>:
      - LESS_THAN          # comparator: LESS_THAN or GREATER_THAN
      - 100.0              # threshold (float or int)
```

The constraint *name* is one of two things — pick the right one or the
run will fail at instantiation:

**Pattern A — observable name (RECOMMENDED for beam loss).** The
environment plugin declares an observable (e.g. `lcls_ii` declares
`"beam_loss"` in its class `observables` list) and computes it inside
`get_observables()`. The env reads a specific PV controlled by an
env-level *parameter* (e.g. `loss_pv` for `lcls_ii`). To use it:

```yaml
environment:
  name: lcls_ii
  params:
    loss_pv: "LBLM:SPS:870:BS:I0_LOSS"   # site-specific beam-loss PV
    # other env params (method, event_code, etc.) as needed

vocs:
  variables:
    QUAD:LTUH:440:BCTRL: [-7.4, -7.1]
  objectives:
    hxr_pulse_intensity_p80: MAXIMIZE
  constraints:
    beam_loss:                # ← the OBSERVABLE name, not the PV
      - LESS_THAN
      - 100.0

# Mirrors `vocs.constraints` keys. Required by Badger's loader; usually
# empty `formula` + empty `variable_mapping` when the constraint is just
# an observable reference (no math).
constraint_formulas:
  beam_loss:
    formula: ""
    variable_mapping: {}

# Optional but important: names listed here cause the run to be aborted
# (not just penalized) on violation. Use for safety-critical constraints.
critical_constraint_names:
  - beam_loss
```

**Pattern B — raw PV name.** If you want to constrain a PV the env
doesn't expose as an observable, put the PV name directly in
`vocs.constraints`. Badger reads it via the interface. Still mirror
the key in `constraint_formulas` with empty values.

```yaml
vocs:
  constraints:
    BLEN:HTR:350:0:RAW:
      - GREATER_THAN
      - 1900.0
constraint_formulas:
  BLEN:HTR:350:0:RAW:
    formula: ""
    variable_mapping: {}
```

**Resolution rules**:
1. If the constraint name matches an entry in the env's class-level
   `observables` list (check via `load_environment_bounds(env)`'s
   `observables` field), use **Pattern A** and set the relevant env
   param (e.g., `loss_pv`) in `environment.params`.
2. Otherwise treat it as a raw PV (**Pattern B**).
3. **Do NOT** put the raw beam-loss PV (e.g. `LBLM:SPS:870:BS:I0_LOSS`)
   directly under `vocs.constraints` for an `lcls_ii` env — that mixes
   the two patterns. Instead, put the PV in `environment.params.loss_pv`
   and reference the observable name `beam_loss` in `vocs.constraints`.
4. **`loss_pv` in env params ≠ `beam_loss` observable available**. Some
   envs declare `loss_pv` but don't expose `beam_loss` as an observable
   (e.g., `cu_hxr/lcls` — copper HXR — declares `loss_pv` but it's
   unused dead config and `beam_loss` is NOT observable). Always
   verify via `load_environment_bounds(env)["observables"]`. If
   `beam_loss` isn't there, either omit the loss constraint or use
   Pattern B with the actual loss PV.

**To find the correct env param name** for a given observable
(e.g. which param controls `beam_loss`), grep the env's `__init__.py`.
For `lcls_ii` the answer is `loss_pv`; for other envs and other
observables (orbit, charge, BSA channel), the param name varies.
When in doubt, ask the user before guessing.

Present a short summary (env, knobs, objective, generator, initial points,
proposed ranges) and **ask the user for approval** before saving.

On approval, call `save_routine_draft(routine_dict)`. Report the saved path.

## Step 6 — Offer to run (optional)

After the draft is saved, ask the user whether they want to run it now.
If yes, call `run_routine(<saved_path>)` — default mode launches the
Badger Qt GUI (the user sees live convergence plots beside the terminal)
and `--auto-run` starts optimization immediately.

- If the user wants to monitor progress via a convergence UI: use the
  default `headless=False`.
- If the user wants the evaluation stream in the terminal / log instead:
  use `headless=True`. The log file is still produced under
  `_agent_data/runs/`.
- To re-run a routine from a past archive file (not a freshly-proposed
  one), pass the archive-relative path; the tool accepts paths under
  `${BADGER_ARCHIVE_ROOT}/` in addition to the proposed-routines dir.

`run_routine` returns `{pid, log_path, mode}` immediately — the
optimization runs as a detached process. Report the PID and log path to
the user so they can tail the log or `kill <pid>` if needed.

Once the user confirms the run has finished (or you want to inspect its
archive YAML), call `refresh_archive()` to force-index the new run file
so it shows up in subsequent `search_runs` queries. `search_runs` does
an auto-throttled refresh on its own, but after a fresh run you may
want the immediate, forced version.

**Important**: `run_routine` triggers real optimization runs that write
to live control-system PVs. NEVER call it without the user's explicit
go-ahead after they've reviewed the proposed knobs and ranges in Step 5.

---

## Anti-patterns

- **NEVER** load the full eval `data` dict — use `extract_run_recipe`
  which returns only the objective trend columns.
- **NEVER** propose a routine without a live machine read (step 4).
  If the read returns mock data, surface that clearly — let the user
  decide whether to proceed.
- **NEVER** bypass `save_routine_draft` — it validates via Badger's
  Pydantic model and sandbox-writes. The `Write` / `Edit` tools are
  blocked outside the Claude Code memory dir on purpose; using them
  for routine YAMLs WILL fail and should not even be attempted.
- **If `save_routine_draft` returns `{ok: false, error: ...}`**, show
  the full `error` text to the user verbatim. Do NOT re-interpret it
  or claim a "transport issue" — the error comes from Badger's Pydantic
  validator and is precise about which field is wrong. Adjust the
  routine dict to match what the error describes, then retry. The
  tool auto-flattens `generator.params` once; other field shape
  mistakes require a real fix in the dict you pass.
- **NEVER** fabricate knob PV names that weren't in the reference runs
  or the environment definition.
- **NEVER** set `control_system.type: epics` or other live-hardware
  settings in the routine. The draft is for operator review, not
  autonomous execution.
- **NEVER** call `run_routine` without the user's explicit approval
  at Step 5. A saved draft is not an authorization to run.
- **NEVER** call `logbook-search` / `logbook-deep-research` / ARIEL
  tools from this skill. On ACR those services aren't reachable.

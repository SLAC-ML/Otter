---
id: generator-hyperparameter-defaults
title: Sensible hyper-parameter defaults & tuning ranges per xopt generator
decision_point: hyperparameters
keywords: [hyperparameter, hyperparameters, defaults, beta, ucb, n_monte_carlo_samples, turbo, turbo_controller, max_travel_distances, n_candidates, numerical_optimizer, adaptive, initial_simplex, step, noise, settings, tuning, config]
applies_to:
  generators: [expected_improvement, upper_confidence_bound, time_dependent_upper_confidence_bound, bayesian_exploration, mobo, neldermead, rcds]
  envs: []
  beamlines: []
  objectives: []
trust: vetted
source: "xopt 3.x generator Pydantic models + BoTorch defaults + accelerator BO practice"
updated: 2026-06-26
---

# Per-generator hyper-parameter defaults

Use these when no historical run exists to copy hyper-parameters from. **Field
names are exactly as xopt spells them** — they go flat at the top level of the
`generator` block (NOT nested under `generator.params`), and Badger validates
them against the generator's Pydantic model at `save_routine_draft`. If a field
below is not accepted by the installed xopt version, drop it rather than guess.

> All values are *starting points* tagged `source:"knowledge"`. Surface them to
> the user; they are algorithm defaults (not safety-relevant), so they may be
> auto-accepted unless the user wants to review.

## Bayesian optimization — common fields

These apply to `expected_improvement`, `upper_confidence_bound`,
`time_dependent_upper_confidence_bound`, `bayesian_exploration`, `mobo`:

| Field | Default | Range / when to change |
|-------|---------|------------------------|
| `n_candidates` | `1` | Keep `1` for sequential online tuning (one setting evaluated at a time). |
| `n_monte_carlo_samples` | `128` | 64–512. Higher = smoother acquisition estimate, slower. 128 is a good balance. |
| `turbo_controller` | `null` (off) | Set to a trust-region controller when knobs are many or you want to **bound how far the optimizer steps** from the current point (safety / local search). Leave off for standard global BO. |
| `max_travel_distances` | unset | Per-knob fractional cap on how far a step may move from the current value — a **safety lever** for live machines. Set when operators want to limit excursions. |
| `numerical_optimizer` | default | The acquisition-function optimizer; leave at the generator default unless you have a reason. |

### `upper_confidence_bound`
- `beta`: **`2.0`** default. This is the exploration/exploitation knob —
  higher `beta` explores more, lower exploits more. Typical range **`0.5`–`5.0`**.
  Use ~`2.0` for general tuning, lower (~`1.0`) once near the optimum.

### `expected_improvement`
- No `beta`. Uses the common BO fields above. Solid default acquisition for
  single-objective improvement.

### `mobo` (multi-objective BO)
- Requires a **reference point** for the objectives (the worst-acceptable value
  per objective) to compute hypervolume — confirm it with the user or derive
  from observed/bound values. Uses the common BO fields above.

## `neldermead` (simplex)
| Field | Default | Notes |
|-------|---------|-------|
| `adaptive` | `true` | Adaptive simplex parameters — generally better for higher-dimensional problems. |
| `initial_simplex` | unset | Optionally seed the starting simplex; otherwise derived from the initial point + bounds. |
- No surrogate model; sensitive to noise. Best for cheap, low-noise, few-knob polishing.

## `rcds` (robust conjugate direction search)
- Designed for **noisy** online accelerator knobs. Key knobs control the
  initial step size and the noise level estimate (consult the installed xopt
  `rcds` model for the exact field names — they have varied across versions).
  Start with the generator defaults and only tune step/noise if convergence is
  poor; record what you set with `source:"knowledge"`.

## Verification reminder
Whatever you set here is still gated by `save_routine_draft`'s Pydantic
validation. If it returns an `extra_forbidden` / unknown-field error, show the
error verbatim and remove the offending field — do **not** invent a fix.

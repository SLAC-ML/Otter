---
id: n-initial-and-sampling
title: How many initial points, and how to sample them
decision_point: initialization
keywords: [n_initial, initial points, initial_points, initialization, sampling, latin hypercube, latin_hypercube, random, seed, warmup, how many points, DOE]
applies_to:
  generators: [expected_improvement, upper_confidence_bound, bayesian_exploration, mobo, neldermead, random, latin_hypercube]
  envs: []
  beamlines: []
  objectives: []
trust: vetted
source: "Bayesian-optimization practice; xopt initial-sampling generators"
updated: 2026-06-26
---

# Initial points (`n_initial`) and sampling method

This formalizes the one routine decision that was already a static heuristic.
Use it directly when no run dictates a different count.

## How many initial points

Let **k = number of variables (knobs)** in the routine.

| Generator family | `n_initial` | Rationale |
|------------------|-------------|-----------|
| Bayesian optimization (`expected_improvement`, `upper_confidence_bound`, `bayesian_exploration`, `mobo`, …) | **2k–3k** (≈ 2× to 3× the knob count) | The surrogate model needs enough spread to fit before its acquisition function is meaningful. Use the lower end (2k) when evals are expensive, the higher end (3k) when noise is high. |
| Simplex (`neldermead`) | **~k+1** (effectively 1× the knob count, the simplex vertices) | A simplex in k dimensions has k+1 vertices; it does not benefit from a large random warmup. |
| Pure sampling (`random`, `latin_hypercube`) | n/a | These *are* the sampling — `n_initial` is just the total budget you want. |

Round to a sensible integer and state it to the user with `source:"knowledge"`.
For very high knob counts the 2k–3k rule can get large; cap it to a fraction of
the total eval budget and say so.

## Sampling method for the initial points

- Prefer **Latin hypercube** (`latin_hypercube`) over uniform `random` for the
  initial design — it covers the search space more evenly for the same number of
  points, which gives the surrogate a better first fit.
- Use plain `random` only if Latin-hypercube seeding is unavailable or the user
  asks for it.

## Always intersect with real bounds
The initial points must fall inside the **reconciled** per-knob range from
Step 4 (`max(env_soft_min, hardware_drvl)` … `min(env_soft_max, hardware_drvh)`),
not the nominal knowledge range. Initialization knowledge supplies the *count
and method*, never the bounds — those come from the live machine.

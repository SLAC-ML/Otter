---
id: generator-selection-guide
title: Choosing an xopt generator (algorithm) for a Badger routine
decision_point: generator-selection
keywords: [generator, algorithm, choose, select, which algorithm, BO, bayesian optimization, ucb, expected improvement, nelder-mead, simplex, rcds, extremum seeking, multi-objective, mobo, nsga, noisy, single objective, recommendation]
applies_to:
  generators: [expected_improvement, upper_confidence_bound, time_dependent_upper_confidence_bound, bayesian_exploration, mobo, mggpo, neldermead, rcds, extremum_seeking, nsga2, cnsga, random, latin_hypercube]
  envs: []
  beamlines: []
  objectives: []
trust: vetted
source: "xopt 3.x generator registry (xopt.generators) + BoTorch / Bayesian-optimization practice"
updated: 2026-06-26
---

# Choosing an xopt generator

Use this when there is **no historical run** to copy an algorithm from. Pick the
generator whose assumptions match the problem, then take its hyper-parameters
from `hyperparameters/defaults.md`. Every name below is the exact xopt registry
key — Badger validates `generator.name` against `get_generator(name)`, so do
not invent or paraphrase names.

## Quick decision table

| Situation | Recommended generator | Notes |
|-----------|----------------------|-------|
| **Default for online accelerator tuning** — noisy single objective, ≲ ~15–20 knobs, one eval at a time | `expected_improvement` or `upper_confidence_bound` | Sample-efficient Bayesian optimization (BO). UCB is the more common LCLS/FACET default; EI is a fine alternative. |
| Want more **exploration** / mapping the response, not just the optimum | `bayesian_exploration` | BO variant that seeks information, not just improvement. |
| Objective **drifts in time** during the run | `time_dependent_upper_confidence_bound` | UCB with a time-aware model. |
| **Multiple competing objectives** (Pareto front) | `mobo` (model-based) or `cnsga` / `nsga2` (evolutionary) | Use `mobo` for expensive evals (sample-efficient); `cnsga`/`nsga2` when evals are cheap and you can afford a population. |
| Multi-objective **with** a learned model + genetic search | `mggpo` | Model-guided multi-objective; heavier. |
| Cheap, **low-noise**, smooth local polish near a known good point | `neldermead` | Classic simplex. Few knobs, fast, no model. Sensitive to noise. |
| **Noise-robust local** optimization, online, continuous | `rcds` | Robust Conjugate Direction Search — designed for noisy accelerator knobs. Good when BO struggles with noise/dimension. |
| **Continuous online** seeking / slow feedback, keep dithering around an operating point | `extremum_seeking` | See `generators/extremum-seeking.md`. Different paradigm — continuous perturbation, not batch sampling. |
| Just need **initial samples** / a baseline / DOE | `random` or `latin_hypercube` | Not optimizers. `latin_hypercube` gives better space coverage for seeding (see `initialization/n-initial.md`). |

## How to choose, step by step

1. **Single vs multi-objective?** More than one objective the user genuinely
   trades off → multi-objective (`mobo` if evals are expensive, `cnsga`/`nsga2`
   if cheap). Otherwise continue.
2. **Eval budget / cost?** Each evaluation is a real machine setting + readback
   (expensive, noisy) → prefer **sample-efficient BO** (`expected_improvement` /
   `upper_confidence_bound`). Evals are cheap/simulated → simplex or evolutionary
   are fine.
3. **Noise?** High shot-to-shot noise where BO/simplex stall → `rcds`. Drifting
   objective → `time_dependent_upper_confidence_bound`.
4. **Local polish near a known setpoint, low noise, few knobs?** → `neldermead`.
5. **Continuous feedback / keep-it-near-optimum control** rather than a
   converging search → `extremum_seeking`.

When in doubt for a one-objective online tuning task, **default to
`upper_confidence_bound`** and say so to the user (with `source:"knowledge"`).

## Caveats the skill must honor

- This guide chooses a *family*; the dimension/noise judgement still depends on
  the actual knob list and objective — state your assumption to the user.
- `bax` is intentionally omitted here — it is a specialized
  Bayesian-algorithm-execution generator, not a general tuning default; only use
  it on explicit user request.
- Whatever you pick, its hyper-parameters come from
  `hyperparameters/defaults.md`, and `n_initial` from `initialization/n-initial.md`.

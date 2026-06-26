---
id: extremum-seeking-generator
title: Extremum seeking (ES) generator — usage & tuning
decision_point: hyperparameters
keywords: [extremum seeking, extremum_seeking, ES, scheinker, rotation rate, dither, perturbation, oscillation_size, k, gain, decay_rate, normalize, model-independent, local fine-tuning, online feedback, noisy objective, coupled knobs]
applies_to:
  generators: [extremum_seeking]
  envs: []
  beamlines: []
  objectives: []
trust: vetted
source: "Scheinker, Pang & Rybarcyk, 'Model-independent particle accelerator tuning,' Phys. Rev. ST Accel. Beams 16, 102803 (2013); xopt docstring cites Scheinker et al., IEEE TCST 2021. Field mapping verified against installed xopt extremum_seeking source."
updated: 2026-06-26
---

# Extremum seeking (`extremum_seeking`)

## What it is

ES is a **model-independent feedback optimizer**. Each knob `p_i` is continuously
perturbed by a small sinusoidal dither at its own frequency `ω_i`, and the scalar
cost `C` is fed back into the *phase* of that sinusoid:

```
p_i(n+1) = p_i(n) + Δ·√(α·ω_i)·cos(ω_i·n·Δ + k·C(p(n)))
```

Because the cost enters the dither argument, each knob's oscillation speeds up or
slows down depending on whether a move increased or decreased `C`, so on average
every knob drifts downhill — a dither‑correlate‑integrate gradient estimate that
needs **only scalar samples of `C`**, no model and no measured gradient. As the
dither frequency grows the dynamics converge to plain gradient descent
`dp/dt = −(kΔ/2)·∇C`.

## When to use it

- **Local fine‑tuning** of many coupled knobs against a single noisy scalar
  objective you can measure but not model (beam‑loss / surviving‑current
  minimization, transmission, online matching).
- **Time‑varying** systems (thermal/RF‑phase drift, changing input beam) — ES
  adapts continuously.
- **Not a global optimizer** — it can be trapped in local minima. The standard
  recipe is a global method first (Bayesian / GA), then ES to polish in hardware.
- Stepped **serially**, single objective only — no batch, no multiple objectives,
  no constraints.

(See `generators/selection-guide.md` for how ES compares to BO / RCDS.)

## Tuning — only THREE user fields in xopt

xopt's `extremum_seeking` exposes exactly three tunable fields. The dither
frequencies (`np.linspace(1.0, 1.75, …)`, knobs paired two‑at‑a‑time) and the
internal time step (`dt = 2π/(10·max ω)`) are computed automatically and are
**not** settable — so the paper's advice on choosing `ω_i` and `Δ` is
informational only; you steer behavior through `k`, `oscillation_size`, the VOCS
bounds, and the Badger evaluation cadence.

| xopt field | Default | What it does / how to tune |
|------------|---------|----------------------------|
| `k` | `2.0` | **Feedback gain** — convergence rate ∝ `k`. Raise to speed up / escape a shallow minimum; lower if the loop is oscillatory or divergent. **This is the most important knob** (see stability rule below). |
| `oscillation_size` | `0.1` | **Dither amplitude** in *normalized half‑range units* (xopt normalizes each knob to [−1, 1] via the VOCS bounds), so `0.1` ≈ ±10 % of half‑range. Start `0.05–0.2`; drop to `0.02–0.05` for sensitive knobs or less steady‑state jitter; raise to explore more. Keep it **≪ the safe range** — knobs are clipped to their VOCS bounds and dithered within them. |
| `decay_rate` | `1.0` | **Annealing.** Dither amplitude is multiplied by `decay_rate` each step; `1.0` = constant forever. Set slightly below 1 (`0.999–0.9999`) to shrink the dither as it converges so the loop locks in and stops jittering. |

`vocs` is required (defines the variables, bounds — used for the automatic
[−1, 1] normalization — and the single objective).

## The one rule that matters most: keep `k·|objective|` small

Stability requires the dither frequency to be large relative to `k·C`
(paper: `ω_min/(k·C) > 20`). Since xopt fixes `ω ≈ 1.0–1.75` internally, **you
enforce this through `k` and the objective scale**:

1. **Normalize / pre‑scale your objective to order ~1** in the Badger
   environment (the objective has no scaling field; only the product `k·C` acts).
2. Choose `k` so that `k·|objective|` stays well below ~1.
3. If you change the objective's units/magnitude, rescale `k` inversely to keep
   `k·C` in the same range.

Symptoms of violating this: oscillatory or divergent knob trajectories. Tuning
recipe (paper Sec. III): fix `k` and the dither, get the loop stable, *then*
raise `k` if convergence is too slow.

> ⚠️ The paper's literal example values (`k=250000`, `ω₀=1000–2000`) are **not
> transferable** to xopt — its internal `ω` and normalization differ by orders
> of magnitude. Use the paper only for the `ω/(k·C) > 20` intuition, not as
> literal settings.

## Caveats
- Many knobs share the packed `[1.0, 1.75]` frequency band (paired cos/sin), so
  decoupling is weaker than the paper's well‑separated `ω_i` — expect slower or
  cross‑talky convergence at high knob count.
- Set **tight, safe VOCS bounds**: the dither pushes each knob around within
  them, and `oscillation_size` is in normalized half‑range units, not engineering
  units.
- Confirm the field names against the installed registry
  (`get_generator("extremum_seeking")`) — only `k`, `oscillation_size`,
  `decay_rate` are accepted; anything else fails Badger's Pydantic validation.

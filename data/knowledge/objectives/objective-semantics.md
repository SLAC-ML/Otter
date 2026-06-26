---
id: objective-direction-semantics
title: Inferring objective direction (MAXIMIZE / MINIMIZE) from its name
decision_point: objective-direction
keywords: [objective, direction, maximize, minimize, MAXIMIZE, MINIMIZE, goal, sense, pulse intensity, loss, emittance, spot size, charge, transmission, energy spread]
applies_to:
  generators: []
  envs: []
  beamlines: []
  objectives: []
trust: vetted
source: "Accelerator-physics naming conventions (LCLS/FACET)"
updated: 2026-06-26
---

# Objective direction from the quantity's physical meaning

Use this when no historical run dictates the optimization sense. Match the
objective/observable name against the patterns below; the skill applies the
table mechanically. If a name matches nothing here, **ask the user** rather than
guess the direction.

## Direction table

| Name pattern (case-insensitive substring/glob) | Direction | Why |
|------------------------------------------------|-----------|-----|
| `*pulse_intensity*`, `*pulse_energy*`, `*fel*intensity*` | **MAXIMIZE** | FEL pulse energy — more is better. |
| `*intensity*`, `*brightness*`, `*flux*`, `*yield*` | **MAXIMIZE** | Beam/photon output metrics. |
| `*charge*`, `*current*`, `*transmission*`, `*efficiency*` | **MAXIMIZE** | Want more beam delivered. |
| `*loss*`, `*beam_loss*`, `*blm*` | **MINIMIZE** | Beam loss is bad (and safety-relevant — usually also a constraint). |
| `*emittance*` | **MINIMIZE** | Smaller emittance = better beam quality. |
| `*spot_size*`, `*beam_size*`, `*sigma*`, `*spotsize*` | **MINIMIZE** | Tighter focus. |
| `*energy_spread*`, `*bandwidth*`, `*jitter*` | **MINIMIZE** | Less spread/instability is better. |
| `*background*`, `*dark_current*`, `*halo*` | **MINIMIZE** | Unwanted signal. |

## Notes
- These are **conventions, not laws** — a specific experiment may invert one
  (e.g. deliberately broadening bandwidth). The skill should show the inferred
  direction to the user and let them flip it.
- Beam-loss-type objectives are usually *also* added as a **constraint** — see
  `constraints/beam-loss.md`.
- A `*_p80` / `*_p10` suffix (percentile statistic) does not change the
  direction — strip the suffix and match the base quantity.

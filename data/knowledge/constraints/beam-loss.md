---
id: beam-loss-constraint
title: Beam-loss constraints for FEL tuning (LCLS cu_hxr / UNDH)
decision_point: constraint-selection
keywords: [constraint, beam loss, beam_loss, CBLM, BLM, loss monitor, UNDH, I1_LOSS, LBLM, MPS, BCS, safety, critical constraint, threshold, FEL tuning, HXR, cu_hxr, undulator, loss_pv]
applies_to:
  generators: []
  envs: [cu_hxr, lcls_ii]
  beamlines: [UNDH]
  objectives: [hxr_pulse_intensity, sxr_pulse_intensity, fel]
trust: curated
source: "Operator notes (Z. Zhang, past NC Badger tuning) + SLAC Beam Line Map UNDH (SLAC-I-040-202-001-35, 2025-09-19). CBLM unit numbering UNVERIFIED against live PVs — see warning."
updated: 2026-06-26
---

# Beam-loss constraints (LCLS HXR undulator hall)

When tuning an FEL objective (HXR/SXR pulse intensity) you almost always want a
**beam-loss constraint** so the optimizer can't trade beam loss for intensity.
This is **safety-relevant** → the operator must approve the PV + threshold
(per the skill's Step 5 approval gating), and the PV must pass the Step 4d live
verification before it enters a routine.

## ⚠️ Verify the CBLM unit numbers live — two sources disagree

| Source | CBLM loss-monitor units |
|--------|-------------------------|
| Operator notes (used in past NC Badger runs) | `CBLM:UNDH:1375:I1_LOSS`, `1475`, `1575`, … `2275` |
| SLAC Beam Line Map UNDH (official, 2025-09) | `CBLM:UNDH:1310:I1_LOSS`, `1410`, `1510`, … `4710` (the **X10** series; on the map `1375` is a chicane bend `BEND:UNDH:1375`, not a CBLM) |

These conventions conflict. **Before relying on a specific PV, confirm it reads
back `source:"live"` via `read_live_machine`** (the Step 4d gate already enforces
this — a non-existent PV fails closed). When in doubt, ask the operator which
unit numbers the live `I1_LOSS` PVs actually use. (Contact for monitor
location detail: Alan Fisher.)

## How to read / constrain the signal

- The loss signal is **negative**; **more negative = more loss**, near zero is good.
- So the constraint is a **floor**: keep the value **above** a negative threshold
  → comparator **`GREATER_THAN`**.
- **Threshold guidance** (operator experience, copper/NC tuning):
  - Near zero is ideal; **above −10 mV** is generally good, but −10 may be **too
    tight to allow much tuning**.
  - Past NC Badger runs tripped mostly on the **first undulator monitor**, where a
    tolerance of **`GREATER_THAN −30` (mV)** was used — a reasonable default.
  - **MPS trip** is uncertain, thought to be **~ −100 mV**. Never set the
    constraint floor below the MPS level; widen toward −50…−80 only if −30 is too
    restrictive, and confirm headroom to MPS with the operator.
- **Primary monitor** = the first one in the undulator (notes: `1375`; map:
  `1410`/`1310`). Constrain that one first; add more downstream monitors if loss
  shows up elsewhere.

### Hard / soft variants (LCLS)
Each location typically has hard/soft beam-rate variants and buffer versions, e.g.
`CBLM:UNDH:1375:I1_LOSSCUHBR` (Copper Hard Beam Rate, scalar),
`...LOSSCUSBR` (Copper Soft Beam Rate, scalar),
`...LOSSHSTCUHBR` / `...LOSSHSTCUSBR` (2800-point buffers).
Constrain the **scalar `I1_LOSS`** (or the relevant hard/soft scalar) — not a
buffer PV.

## Wiring it into the routine

`cu_hxr` does **not** expose a `beam_loss` observable (its `loss_pv` is dead
config), so use **Pattern B — raw PV constraint** (verify against
`load_environment_bounds(env)["observables"]` first):

```yaml
vocs:
  constraints:
    CBLM:UNDH:1375:I1_LOSS:        # ← confirm the exact unit live (see warning)
      - GREATER_THAN
      - -30.0                      # mV; widen toward -50..-80 if too tight, never past MPS (~-100)
constraint_formulas:
  CBLM:UNDH:1375:I1_LOSS:
    formula: ""
    variable_mapping: {}
critical_constraint_names:
  - CBLM:UNDH:1375:I1_LOSS         # abort (not just penalize) on violation — safety
```

For `lcls_ii` (which *does* expose `beam_loss`), use **Pattern A** instead — set
`environment.params.loss_pv` and reference the observable name `beam_loss` in
`vocs.constraints` (see the "Adding constraints" section in the propose-routine
skill).

## Related tuning knobs (from the UNDH map)

The undulator hall is a regular lattice of ~35 near-identical cells (13–47). For a
loss at `CBLM:UNDH:<N>10` (cell n, X10 series), the nearest knobs follow a fixed
unit offset:

| Device near a CBLM at unit `N10` | Unit | Role |
|----------------------------------|------|------|
| `QUAD:UNDH:N80` | CBLM + 70 | Undulator-break quad — strongest local focusing/steering knob |
| `XCOR:UNDH:N80` / `YCOR:UNDH:N80` | CBLM + 70 | Trim correctors co-located with the quad — **direct orbit knobs** to steer beam off the aperture causing the loss |
| `EFC:UNDH:N50:X` / `:Y` | CBLM + 40 | On-segment air-coil fast correctors — fine, very-local trajectory knob |
| `BPMS:UNDH:N90` | CBLM + 80 | Orbit reference (not a knob) — use it to decide which corrector to move |

So when a specific CBLM shows loss, the co-located `XCOR/YCOR:UNDH:N80` (and the
`EFC:N50` air-coils) are the natural knobs to reduce it. Special non-periodic
regions: the entrance CBX chicane (~units 1330–1375), the CBX21–24 chicane (~2130–2175),
and the BCXHS self-seeding chicane + DIAMOND crystal in cell 28 (`XTAL:UNDH:2850`).

> This cell→device mapping is rich enough to seed a dedicated **knob-selection**
> knowledge doc later (Phase 3) — for now it lives here as constraint context.

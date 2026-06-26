# Otter knowledge pack

Curated, **offline** optimization knowledge that lets the `propose-routine`
(and later `auto-tune`) skill compose a sound Badger routine **when there are
no — or few — historical runs** to learn from.

This is the static counterpart to the run archive: where `search_runs` returns
*evidence from past runs*, the tools `search_knowledge` / `get_knowledge_doc`
return *codified knowledge* (algorithm docs, sensible defaults, constraint
conventions, recommended PVs). Knowledge is a **prior and a fallback, never an
override** — see "Provenance & trust" below.

## Why this shape

- **No embeddings, no network.** Otter runs on the ACR with no external
  internet, and there is no embeddings API. Retrieval is a transparent
  keyword/token scorer over the frontmatter + body of these files
  (`services/badger-archive-mcp/knowledge.py`). The corpus is small and keyed
  to a fixed vocabulary (the ~15 xopt generators), so keyword + alias matching
  has high precision without a model.
- **Survives osprey regen.** `data/` is not tracked by `.osprey-manifest.json`,
  so `osprey ... regen` never touches this pack.
- **Reuses existing patterns.** Same idea as `data/channel_databases/`; served
  through the existing `badger-archive` FastMCP server.

## Layout

```
data/knowledge/
  generators/        algorithm selection + per-generator notes
  hyperparameters/   sensible defaults & tuning ranges per generator
  initialization/    n_initial + sampling-method heuristics
  objectives/        objective-name -> MAXIMIZE/MINIMIZE semantics
  constraints/       which constraints to add, thresholds, safety PVs
```

## File format

Each doc is Markdown with a YAML frontmatter block:

```yaml
---
id: generator-selection-guide          # unique, kebab-case; the doc_id used by the tools
title: Choosing an xopt generator       # human-readable
decision_point: generator-selection     # one taxonomy key (see below)
keywords: [generator, algorithm, BO, bayesian, choose, select]
applies_to:
  generators: [expected_improvement, upper_confidence_bound]  # [] = all / generic
  envs: []                              # [] = facility-independent
  beamlines: []
  objectives: []
trust: vetted                           # curated | vetted | draft
source: "xopt 3.x registry + BoTorch docs"   # citation
updated: 2026-06-26                      # ISO date
---

# Body: human-readable prose / tables the agent reads directly.
```

`decision_point` is one of:
`generator-selection`, `hyperparameters`, `initialization`, `objective-direction`,
`constraint-selection`, `constraint-resolution`, `env-params`, `variable-ranges`,
`knob-selection`, `knob-staging`.

`trust` tiers:

| tier      | meaning                                                        |
|-----------|---------------------------------------------------------------|
| `curated` | facility-reviewed; safe to rely on (still verified live)      |
| `vetted`  | distilled from authoritative docs/papers; sound but generic   |
| `draft`   | provisional / placeholder; surface to the user, do not trust  |

## Authoring

To add knowledge: drop a `.md` file with complete frontmatter into the right
sub-directory. No code change — the tools walk the tree live. To **ingest a
paper/manual**, distill its actionable defaults into a doc *with a citation* and
the right `trust` tier; store the distilled note, not the raw PDF (keeps
retrieval keyword-friendly).

**Rule:** any generator or VOCS field name referenced here must exist in the
installed xopt registry, or Badger's Pydantic validator will reject the routine
at `save_routine_draft`. Keep field names exactly as xopt spells them.

## Provenance & trust (read before relying on a doc)

Strict precedence — knowledge never overrides a confirmed machine fact:

> **LIVE read (`source:"live"`) › env definition / real run recipe › KNOWLEDGE › nothing**

The skill must:
1. tag every value it lifts from here with `source:"knowledge"` and show the
   trust tier + citation in its per-knob provenance table;
2. **verify** any knowledge-sourced PV against `load_environment_bounds` /
   `read_live_machine`, and any constraint observable against the env's
   `observables[]`, before it enters a routine — unverifiable values are
   dropped or escalated to the user;
3. require user approval for safety-relevant fields (constraints,
   write-relevant ranges); documented algorithm defaults may be auto-accepted.

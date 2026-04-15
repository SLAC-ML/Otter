---
name: propose-routines
description: >
  Generate a new Badger routine YAML draft by learning from a set of
  past runs. Writes the draft to the sandboxed output directory
  (_agent_data/proposed_routines/) — never to the live archive.
summary: Draft a Badger routine YAML from past-run evidence
---

# Propose Routines

Draft a Badger routine YAML based on prior runs the user pointed at (or
the `analyze-runs` output) and save it under the sandboxed proposals
directory.

## Inputs

- Target objective and direction (MAXIMIZE / MINIMIZE)
- Badger environment name (e.g. `lcls_ii`)
- Generator/algorithm preference (e.g. `expected_improvement`,
  `neldermead`)
- A set of reference run paths whose VOCS (variables + ranges) to learn
  from

## Procedure

1. Load 1–5 reference runs via `load_run(path)` from the
   `badger-archive` MCP server. Extract their VOCS variables, ranges,
   objectives, and generator configs.
2. Reconcile variable lists across runs — union the variables, but
   intersect the ranges (so the proposed ranges are inside all prior
   ranges; safer bounds). Note any variables that weren't present in
   every reference run.
3. Assemble a Badger routine YAML with these top-level keys (match
   Badger 1.4+ format):
   - `name`, `description`, `tags`
   - `environment.name`, `environment.params`
   - `generator.name`, `generator.params`
   - `vocs.variables`, `vocs.objectives`, `vocs.constraints`
   - `initial_points`, `initial_point_actions`
   - `badger_version` (pull from reference runs)
4. Call `write_routine_draft(filename, yaml_text)` on the
   `badger-archive` MCP server. Pick a descriptive basename like
   `proposed-<env>-<objective>-<YYYYMMDD>.yaml`. The tool rejects path
   separators and writes only under `_agent_data/proposed_routines/`.
5. In the conversation, show:
   - The saved path (from the MCP tool's response)
   - A short rationale: which runs informed which variable ranges
   - Any variables that needed clamping or were dropped

## Safety invariants

- **NEVER** attempt to write outside the sandbox. `write_routine_draft`
  will reject it, but don't try.
- **NEVER** fabricate variable names that weren't in the reference
  runs' VOCS.
- **NEVER** suggest `control_system.type: epics` or other live-hardware
  settings. The draft is for operator review, not autonomous execution.
- If reference runs disagree on objective direction, surface the
  conflict in the report and pick the majority or ask via a follow-up
  note.

## Anti-patterns

- DON'T include the draft YAML's full text in the conversation if it's
  >200 lines — point at the saved path instead.
- DON'T call `write_routine_draft` without first loading at least one
  reference run.

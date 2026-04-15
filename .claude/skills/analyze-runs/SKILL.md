---
name: analyze-runs
description: >
  Produce a structured analysis of a set of Badger optimization runs:
  convergence, best/worst evaluations, algorithm/environment mix,
  objective gains. Use after query-runs returns a matching run set.
summary: Summarise convergence and performance across a run set
---

# Analyze Runs

Summarise a set of Badger runs for the user.

## Inputs

- A list of run paths (from `query-runs`)
- Optionally a user question framing the analysis (e.g. "which
  algorithm converged fastest?")

## Procedure

1. Call the `badger-archive` MCP tool `summarise_runs(run_paths)` first
   — it returns aggregate counts, algorithm mix, environment mix,
   evaluations total, and relative objective gains.
2. For up to 3 "interesting" individual runs (best gain, longest, most
   recent) call `load_run(path)` to get full metadata. DO NOT load
   every run — that's expensive.
3. For numeric work (rolling-window convergence plots, variable
   correlations), delegate to the `python` MCP tool. It has pandas and
   matplotlib. Output plots via `artifact_save` (content_type `png` or
   `html`).

## Report structure

Produce a markdown report with these sections:

- **Overview** — count, date range, beamline/environment mix.
- **Algorithms** — table of algorithm → count → median evaluations.
- **Best performers** — top 3 by relative objective gain, with path,
  algorithm, environment, initial→final objective value.
- **Outliers** — any runs with anomalously few/many evaluations, or no
  gain.
- **Suggestions** — one-line hook pointing at `propose-routines` if the
  user might want to generate a new routine based on these findings.

## Anti-patterns

- DON'T call `write_routine_draft` here; that's `propose-routines`.
- DON'T fabricate statistics — if `summarise_runs` returns empty for a
  metric, say so.
- DON'T load more than ~3 full run files; use index data instead.

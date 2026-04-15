---
name: query-runs
description: >
  Given a structured filter dict (typically from the extract-run-filters
  skill), fetch matching Badger runs from the archive and return a
  concise list suitable for downstream analysis.
summary: Fetch Badger runs matching filters
---

# Query Runs

Call the `badger-archive` MCP tool `list_runs` with the filter dict,
then return a compact list of matching runs.

## Input

A JSON filter object produced by `extract-run-filters`. Fields are all
optional; pass through whatever is present.

## Procedure

1. Call `list_runs(...)` with the filter fields. Pass `limit` if the
   user specified a count; otherwise default to 20 to keep context
   tight.
2. If the result is empty, relax the most restrictive filter one step
   (drop `objective`, then `algorithm`, then widen time range by 2×)
   and retry once. If still empty, report "no runs matched" with the
   filters that were applied.
3. If the result is long (>50 runs), call `summarise_runs` on the full
   set and return the summary plus the top-10 paths, rather than dumping
   every row.

## Output

A compact JSON with:

```json
{
  "filters_applied": { ... },
  "count": N,
  "runs": [
    {
      "path": "cu_hxr/.../xxx.yaml",
      "timestamp": "2025-12-06T09:16:59",
      "algorithm": "expected_improvement",
      "beamline": "cu_hxr",
      "environment": "lcls_ii",
      "objectives": ["pulse_intensity_p80"],
      "num_evaluations": 30,
      "final_objective_values": { "pulse_intensity_p80": 0.82 }
    },
    ...
  ]
}
```

Only include the fields above — the full per-run metadata is expensive;
downstream skills will call `load_run(path)` when they need more.

## Anti-patterns

- DON'T call `load_run` from here — keep payloads small; analyze-runs
  handles deep loads.
- DON'T reformat the archive; just pass-through what the MCP tool
  returns, trimmed to the fields above.

---
name: extract-run-filters
description: >
  Parse a natural-language query about past Badger optimization runs into
  a structured filter dict. Use whenever the user references prior runs
  (e.g. "last week's SXR runs", "neldermead runs on injector", "the
  best-performing expected_improvement run from December").
summary: Parse user query into Badger archive filters
---

# Extract Run Filters

Turn a free-form user query into a structured filter object that the
`query-runs` skill can feed to the `badger-archive` MCP server.

## Output contract

Emit a single JSON object with these fields (omit keys when the user
didn't specify them):

```json
{
  "time_start": "ISO-8601 string or null",
  "time_end":   "ISO-8601 string or null",
  "beamline":   "e.g. sc_sxr, cu_hxr, sc_bsyd, dev, ...",
  "algorithm":  "e.g. expected_improvement, neldermead, ...",
  "badger_environment": "e.g. lcls_ii, sphere, ...",
  "objective":  "objective PV or name substring",
  "sort_order": "newest_first | oldest_first",
  "limit":      "integer"
}
```

## Facet discovery

When in doubt about valid values, call the `badger-archive` MCP tool
`list_facets` — it returns the distinct beamlines, algorithms,
environments, and objectives currently in the archive. Don't hardcode
lists; the archive evolves.

## Disambiguation rules

- **"beamline" terminology**: the archive's top-level directories are
  facility/section names (e.g. `cu_hxr` = Cu linac HXR, `sc_sxr` = SC
  linac SXR). Users may say "HXR runs" or "the soft side" — map to the
  right directory by checking `list_facets()`.
- **Algorithm aliases**: "BO" / "Bayesian" → `expected_improvement`;
  "simplex" / "NM" → `neldermead`. Verify against the facet list before
  committing.
- **Time windows**: "yesterday", "last week", "past 24h" — resolve to
  absolute ISO timestamps using today's date. Prefer UTC.
- **"Last N runs" or "most recent"**: set `limit: N` (default 10 if
  unspecified) and `sort_order: newest_first`.
- **Ambiguous queries**: emit your best guess and also call out the
  ambiguity in a one-line note after the JSON. Don't ask the user
  mid-skill; the orchestrator will handle follow-ups.

## Output format

Return ONLY the JSON object (code-fenced) followed by an optional
one-line note if assumptions were made. No prose, no headers. The
orchestrator parses the JSON and passes it to `query-runs`.

## Anti-patterns

- NEVER invent facet values not in `list_facets()`.
- NEVER load or analyze runs here — downstream skills handle that.
- NEVER write files or propose routines from this skill.

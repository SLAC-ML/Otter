# badger-archive MCP server

Read-only access to the Badger optimization-run archive and the offline
knowledge pack, plus sandboxed write / run tools for proposed routines and
auto-tune campaigns.

## Tools

| Tool                      | Purpose                                                              |
|---------------------------|---------------------------------------------------------------------|
| `search_runs`             | Keyword + structured filter over the archive index (lean rows)      |
| `extract_run_recipe`      | VOCS, generator, env, objective trend for one run (no full data)    |
| `search_knowledge`        | Keyword search over the offline knowledge pack (`data/knowledge/`)  |
| `get_knowledge_doc`       | Full text of one knowledge doc by `doc_id` (progressive disclosure) |
| `list_environments`       | Walk the Badger resources mirror, list env plugins                  |
| `load_environment_bounds` | Soft variable bounds + observable list from an env file             |
| `read_live_machine`       | Current PV values + `.DRVL`/`.DRVH` via EPICS gateway               |
| `refresh_archive`         | Force a re-scan of the archive on disk                              |
| `save_routine_draft`      | Validate via Badger's Pydantic model, sandbox-save the routine YAML |
| `run_routine`             | Launch `badger run <routine>` as a detached subprocess              |
| `start_campaign` …        | Auto-tune campaign primitives (run/poll/control/best/rank knobs)    |

`search_knowledge` / `get_knowledge_doc` are the static counterpart to the run
archive: when `search_runs` finds no/few runs for the requested algorithm, the
`propose-routine` skill falls back to curated knowledge (generator selection,
hyper-parameter defaults, objective semantics, constraint conventions) instead
of hard-stopping. Knowledge is a prior, never an override — see
`data/knowledge/README.md` for the provenance & trust contract.

## Environment

| Var                     | Purpose                                                  |
|-------------------------|----------------------------------------------------------|
| `BADGER_ARCHIVE_ROOT`   | Absolute path to the archive root                        |
| `BADGER_RESOURCES_ROOT` | Resources mirror (env plugins)                           |
| `KNOWLEDGE_ROOT`        | Offline knowledge pack (default `<OTTER_ROOT>/data/knowledge`) |
| `OTTER_ROOT`            | Project root — sandbox writes land under it              |

On S3DF: `BADGER_ARCHIVE_ROOT=/sdf/group/mli/zhezhang/AgenticOpt/badger-archive`.
On ACR:  `BADGER_ARCHIVE_ROOT=/home/physics/badger/archive` (read directly, no mirror).

## Index

On first run, builds `$BADGER_ARCHIVE_ROOT/.otter_index.json` (version 2.0).
Rebuild by deleting the file. Building takes seconds to minutes depending on
archive size.

## Safety

The `write_routine_draft` tool rejects any `filename` containing path
separators or `..`. The destination is hard-coded to
`$OTTER_ROOT/_agent_data/proposed_routines/`. No other write path exists.

# badger-archive MCP server

Read-only access to the Badger optimization-run archive, plus one sandboxed
write tool for proposed routines.

## Tools

| Tool                  | Purpose                                                   |
|-----------------------|-----------------------------------------------------------|
| `health`              | Report archive reachability and index size                |
| `list_runs`           | Filter index rows by time / beamline / algorithm / env    |
| `load_run`            | Parse a single run YAML and return full metadata          |
| `summarise_runs`      | Aggregate stats across a list of runs                     |
| `list_facets`         | Distinct values for each filter (autocomplete aid)        |
| `write_routine_draft` | Write a proposed routine YAML under `_agent_data/proposed_routines/` only |

## Environment

| Var                    | Purpose                                         |
|------------------------|-------------------------------------------------|
| `BADGER_ARCHIVE_ROOT`  | Absolute path to the archive root               |
| `OTTER_ROOT`           | Project root — sandbox writes land under it     |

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

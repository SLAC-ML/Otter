"""
Badger Archive MCP Server.

Exposes read-only queries over the Badger run archive plus one sandboxed
write path (routine-draft output under `_agent_data/proposed_routines/`).

Env vars:
    BADGER_ARCHIVE_ROOT — absolute path to the archive root
    OTTER_ROOT          — project root; sandbox writes land under here
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from archive import BadgerArchiveDataSource

ARCHIVE_ROOT = os.environ.get("BADGER_ARCHIVE_ROOT")
OTTER_ROOT = os.environ.get("OTTER_ROOT")

if not ARCHIVE_ROOT:
    raise RuntimeError("BADGER_ARCHIVE_ROOT environment variable is required")
if not OTTER_ROOT:
    raise RuntimeError("OTTER_ROOT environment variable is required")

PROPOSED_DIR = Path(OTTER_ROOT) / "_agent_data" / "proposed_routines"
PROPOSED_DIR.mkdir(parents=True, exist_ok=True)

_archive: BadgerArchiveDataSource | None = None


def archive() -> BadgerArchiveDataSource:
    global _archive
    if _archive is None:
        _archive = BadgerArchiveDataSource(ARCHIVE_ROOT)
    return _archive


mcp = FastMCP("badger-archive")


@mcp.tool()
def health() -> dict[str, Any]:
    """Return archive health + index size."""
    a = archive()
    return {
        "ok": a.health_check(),
        "archive_root": str(a.archive_root),
        "total_runs": (a.index or {}).get("total_runs", 0),
        "index_version": (a.index or {}).get("version"),
    }


@mcp.tool()
def list_runs(
    time_start: str | None = None,
    time_end: str | None = None,
    beamline: str | None = None,
    algorithm: str | None = None,
    badger_environment: str | None = None,
    objective: str | None = None,
    sort_order: str = "newest_first",
    limit: int | None = 50,
) -> list[dict[str, Any]]:
    """
    Filter the archive index and return matching run metadata rows.

    Args:
        time_start: ISO timestamp — inclusive lower bound (e.g. "2025-12-01T00:00:00")
        time_end: ISO timestamp — inclusive upper bound
        beamline: directory-level facility name (e.g. "sc_sxr", "cu_hxr")
        algorithm: Badger generator name (e.g. "expected_improvement", "neldermead")
        badger_environment: environment name from run YAML (e.g. "lcls_ii")
        objective: filter to runs that optimize this objective name
        sort_order: "newest_first" (default) or "oldest_first"
        limit: max rows returned (None = no limit). Default 50 keeps payloads small.
    """
    time_range = None
    if time_start or time_end:
        time_range = {"start": time_start, "end": time_end}
    return archive().list_runs(
        time_range=time_range,
        beamline=beamline,
        algorithm=algorithm,
        badger_environment=badger_environment,
        objective=objective,
        sort_order=sort_order,
        limit=limit,
    )


@mcp.tool()
def load_run(run_path: str) -> dict[str, Any]:
    """
    Parse the given run YAML and return full metadata (VOCS, evaluations,
    environment/generator config).

    Args:
        run_path: archive-relative path, e.g.
            "sc_sxr/2025/2025-12/2025-12-13/lcls_ii-2025-12-13-065058.yaml"
    """
    return archive().load_run(run_path)


@mcp.tool()
def summarise_runs(run_paths: list[str]) -> dict[str, Any]:
    """
    Aggregate statistics across a set of runs: counts, evaluations, algorithm
    mix, environment mix, relative objective gain (final vs initial).
    """
    return archive().summarise_runs(run_paths)


@mcp.tool()
def list_facets() -> dict[str, Any]:
    """Return distinct values for the main filters (for UI autocomplete)."""
    a = archive()
    if not a.index:
        return {"beamlines": [], "algorithms": [], "environments": [], "objectives": []}
    beamlines, algorithms, environments, objectives = set(), set(), set(), set()
    for r in a.index["runs"]:
        beamlines.add(r["beamline"])
        algorithms.add(r["algorithm"])
        environments.add(r["badger_environment"])
        for obj_dict in r["objectives"]:
            objectives.update(obj_dict.keys())
    return {
        "beamlines": sorted(beamlines),
        "algorithms": sorted(algorithms),
        "environments": sorted(environments),
        "objectives": sorted(objectives),
    }


@mcp.tool()
def write_routine_draft(filename: str, yaml_text: str) -> dict[str, Any]:
    """
    Write a proposed Badger routine YAML to the sandboxed output directory.

    ONLY writes under {OTTER_ROOT}/_agent_data/proposed_routines/. Any path
    component containing "/" or ".." is rejected. Never writes to the
    live archive.

    Args:
        filename: basename only (no directory separators), e.g. "my_routine.yaml"
        yaml_text: full routine YAML as text
    """
    if "/" in filename or "\\" in filename or ".." in filename:
        return {"ok": False, "error": "filename must be a plain basename (no path)"}
    if not filename.endswith(".yaml") and not filename.endswith(".yml"):
        filename = f"{filename}.yaml"
    dest = PROPOSED_DIR / filename
    dest.write_text(yaml_text)
    return {"ok": True, "path": str(dest), "bytes": dest.stat().st_size}


if __name__ == "__main__":
    mcp.run()

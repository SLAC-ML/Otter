"""
Badger Archive MCP Server — lean 6-tool version.

Tools:
    search_runs         — keyword + structured filter over archive index
    extract_run_recipe  — VOCS, generator, env, objective trend (no full data)
    list_environments   — walk the Badger resources mirror
    load_environment_bounds — soft bounds + observable list from env file
    read_live_machine   — current PV values + .DRVL/.DRVH via EPICS gateway
    save_routine_draft  — validate via Badger Pydantic model, sandbox-save

Env vars:
    BADGER_ARCHIVE_ROOT   — archive root (mirrored from ACR)
    BADGER_RESOURCES_ROOT — resources root (mirrored from ACR)
    BADGER_PLUGIN_ROOT    — used by Badger factory (one facility)
    OTTER_ROOT            — project root for sandbox writes
    OTTER_EPICS_GATEWAY   — EPICS gateway address (empty → direct CA)
"""

from __future__ import annotations

import os
from typing import Any

from fastmcp import FastMCP

from archive import BadgerArchiveDataSource
from env_loader import list_environments as _list_environments
from env_loader import load_environment_bounds as _load_environment_bounds
from live_machine import read_live_machine as _read_live_machine
from routine_io import save_routine_draft as _save_routine_draft

ARCHIVE_ROOT = os.environ.get("BADGER_ARCHIVE_ROOT")
if not ARCHIVE_ROOT:
    raise RuntimeError("BADGER_ARCHIVE_ROOT environment variable is required")

_archive: BadgerArchiveDataSource | None = None


def archive() -> BadgerArchiveDataSource:
    global _archive
    if _archive is None:
        _archive = BadgerArchiveDataSource(ARCHIVE_ROOT)
    return _archive


mcp = FastMCP("badger-archive")


# ── Tool 1: search_runs ──────────────────────────────────────────────

@mcp.tool()
def search_runs(
    query: str | None = None,
    time_start: str | None = None,
    time_end: str | None = None,
    beamline: str | None = None,
    algorithm: str | None = None,
    env: str | None = None,
    objective: str | None = None,
    sort_order: str = "newest_first",
    limit: int = 20,
) -> list[dict[str, Any]]:
    """
    Search the Badger run archive. Combines a free-text keyword query
    (matches run name, env, algorithm, beamline) with structured filters.

    Returns lean rows: path, timestamp, beamline, env, algorithm,
    objectives, num_evaluations, final_objective_values.
    """
    time_range = None
    if time_start or time_end:
        time_range = {"start": time_start, "end": time_end}
    return archive().search_runs(
        query=query,
        time_range=time_range,
        limit=limit,
        beamline=beamline,
        algorithm=algorithm,
        badger_environment=env,
        objective=objective,
        sort_order=sort_order,
    )


# ── Tool 2: extract_run_recipe ────────────────────────────────────────

@mcp.tool()
def extract_run_recipe(run_path: str) -> dict[str, Any]:
    """
    Extract the 'recipe' from a historical run YAML: env config, generator
    config, VOCS (variables/objectives/constraints), and the objective
    trend (per-iteration objective values ONLY — NOT the full data dict).

    Use this to learn from a past run when proposing a new routine.
    """
    return archive().extract_recipe(run_path)


# ── Tool 3: list_environments ─────────────────────────────────────────

@mcp.tool()
def list_environments() -> list[dict[str, Any]]:
    """
    Walk the Badger resources mirror and list every environment plugin
    found. Returns name, facility, file path, and first docstring line.
    """
    return _list_environments()


# ── Tool 4: load_environment_bounds ───────────────────────────────────

@mcp.tool()
def load_environment_bounds(
    env_name: str, facility: str | None = None
) -> dict[str, Any]:
    """
    Load a Badger environment plugin and return its soft variable bounds
    and observable names. Soft bounds (from the env file's `variables`
    dict) are often MORE conservative than hardware limits (.DRVL/.DRVH).

    Returns:
        { name, facility, knobs: { pv: [min, max] }, observables: [...] }
    """
    return _load_environment_bounds(env_name, facility)


# ── Tool 5: read_live_machine ─────────────────────────────────────────

@mcp.tool()
def read_live_machine(pv_names: list[str]) -> dict[str, dict[str, Any]]:
    """
    Read current PV values and drive limits (.DRVL/.DRVH) from the
    control system. Uses the EPICS gateway on S3DF or direct CA on ACR.

    Falls back to mock values if the gateway is unreachable.

    Returns per-PV: { value, drvl, drvh, units, ts, source: "live"|"mock" }
    """
    return _read_live_machine(pv_names)


# ── Tool 6: save_routine_draft ────────────────────────────────────────

@mcp.tool()
def save_routine_draft(
    routine_dict: dict[str, Any], filename: str | None = None
) -> dict[str, Any]:
    """
    Validate a routine dict via Badger's Pydantic model and save it to
    the sandboxed output dir (_agent_data/proposed_routines/).

    The routine_dict should follow Badger's Routine schema (see the
    extract_run_recipe output for example shapes).

    Returns { ok: True, path, bytes } on success or
            { ok: False, error: "..." } on validation failure.
    """
    return _save_routine_draft(routine_dict, filename)


if __name__ == "__main__":
    mcp.run()

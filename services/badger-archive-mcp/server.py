"""
Badger Archive MCP Server — lean 6-tool version.

Tools:
    search_runs         — keyword + structured filter over archive index
    extract_run_recipe  — VOCS, generator, env, objective trend (no full data)
    search_knowledge    — keyword search over the offline knowledge pack
    get_knowledge_doc   — full text of one knowledge doc (progressive disclosure)
    list_environments   — walk the Badger resources mirror
    load_environment_bounds — soft bounds + observable list from env file
    read_live_machine   — current PV values + .DRVL/.DRVH via EPICS gateway
    save_routine_draft  — validate via Badger Pydantic model, sandbox-save

Env vars:
    BADGER_ARCHIVE_ROOT   — archive root (mirrored from ACR)
    BADGER_RESOURCES_ROOT — resources root (mirrored from ACR)
    BADGER_PLUGIN_ROOT    — used by Badger factory (one facility)
    KNOWLEDGE_ROOT        — offline knowledge pack (default data/knowledge/)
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
from routine_runner import run_routine as _run_routine
from knowledge import (
    search_knowledge as _search_knowledge,
    get_knowledge_doc as _get_knowledge_doc,
)

# Auto-tune campaign primitives
from auto_tune import (
    start_campaign as _start_campaign,
    run_routine_live as _run_routine_live,
    control_run as _control_run,
    poll_run as _poll_run,
    get_best_point as _get_best_point,
    check_knob_boundaries as _check_knob_boundaries,
    rank_knobs_by_impact as _rank_knobs_by_impact,
)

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


# ── Knowledge fallback: search_knowledge ──────────────────────────────

@mcp.tool()
def search_knowledge(
    query: str | None = None,
    decision_point: str | None = None,
    generator: str | None = None,
    env: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """
    Search Otter's offline KNOWLEDGE PACK — curated algorithm docs, generator
    selection guidance, hyper-parameter defaults, objective semantics,
    constraint conventions. This is the static counterpart to `search_runs`:
    use it to compose a routine grounded in codified knowledge instead of in
    past runs.

    USE THIS when `search_runs` returns NO or FEW (< 2) historical runs for the
    requested algorithm/objective — so the proposal isn't blocked by a lack of
    run history. Pass the same keywords (algorithm name, objective, env). You
    can scope with `decision_point` (one of: generator-selection,
    hyperparameters, initialization, objective-direction, constraint-selection,
    constraint-resolution, env-params, variable-ranges, knob-selection,
    knob-staging), `generator` (exact xopt name), or `env`. An empty `query`
    lists the (filtered) corpus so you can browse what knowledge exists.

    Returns lean rows: doc_id, title, decision_point, trust (curated|vetted|
    draft), source (citation), applies_to, snippet, score. Then call
    `get_knowledge_doc(doc_id)` for the full text of the 1–3 most relevant docs.

    PROVENANCE: knowledge is a prior, never an override. Tag any value you lift
    from a doc with source:"knowledge" + its trust tier, keep it BELOW live
    reads and real run recipes, and still verify knowledge-sourced PVs /
    observables against the live machine before they enter a routine.
    """
    return _search_knowledge(
        query=query,
        decision_point=decision_point,
        generator=generator,
        env=env,
        limit=limit,
    )


# ── Knowledge fallback: get_knowledge_doc ─────────────────────────────

@mcp.tool()
def get_knowledge_doc(doc_id: str) -> dict[str, Any]:
    """
    Return the FULL text (frontmatter + body) of one knowledge doc by its
    `doc_id` (from a `search_knowledge` row). Progressive disclosure — fetch
    full text only for the docs you actually need, exactly as you use
    `extract_run_recipe` after `search_runs`.

    Returns { ok: True, doc_id, title, decision_point, trust, source, updated,
    applies_to, keywords, body, path } on success, or { ok: False, error,
    available: [doc_id,...] } if the id is unknown.
    """
    return _get_knowledge_doc(doc_id)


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
def read_live_machine(pv_names: list[str] | str) -> dict[str, dict[str, Any]]:
    """
    Read current PV values and drive limits (.DRVL/.DRVH) from the
    control system. Uses the EPICS gateway on S3DF or direct CA on ACR.

    Falls back to mock values if the gateway is unreachable.

    Returns per-PV: { value, drvl, drvh, units, ts, source: "live"|"mock" }
    """
    # Some MCP clients JSON-encode list args as strings. Accept either.
    import json
    if isinstance(pv_names, str):
        try:
            parsed = json.loads(pv_names)
            if isinstance(parsed, list):
                pv_names = parsed
            else:
                pv_names = [pv_names]  # treat as a single PV name
        except json.JSONDecodeError:
            pv_names = [pv_names]
    return _read_live_machine(pv_names)


# ── Tool 6: save_routine_draft ────────────────────────────────────────

# ── Tool: refresh_archive ─────────────────────────────────────────────

@mcp.tool()
def refresh_archive(force: bool = True) -> dict[str, Any]:
    """
    Re-scan the Badger archive on disk and pick up any new (or deleted)
    runs since the last refresh.

    `search_runs` already refreshes opportunistically (throttled to
    once per 10 seconds), so normally you do NOT need to call this.
    Call it explicitly when you want a forced, immediate refresh —
    e.g. right after `run_routine` completes and you expect the new
    run YAML to be indexable.

    Args:
        force: if True (default), bypass the auto-throttle.

    Returns { scanned, new, removed } counts, or { skipped: reason }.
    """
    return archive().refresh(force=force)


# ── Tool 7: run_routine ───────────────────────────────────────────────

@mcp.tool()
def run_routine(
    routine_path: str,
    headless: bool = False,
    auto_run: bool = True,
) -> dict[str, Any]:
    """
    Launch `badger run <routine_path>` as a detached subprocess. The
    optimization runs independently of the MCP server — this tool
    returns immediately with the PID and log path.

    Args:
        routine_path: path to a routine YAML file. Must be under either
            ${OTTER_ROOT}/_agent_data/proposed_routines/ (Otter-drafted
            routines) or ${BADGER_ARCHIVE_ROOT}/ (re-run a historical
            routine). Arbitrary paths are rejected.
        headless: False (default) launches Badger's Qt GUI so the user
            sees live convergence plots (requires X forwarding or a
            local display). True streams evaluation data to the log
            file with no GUI.
        auto_run: True (default) starts optimization immediately. False
            makes Badger prompt "Press Y to start" — not useful from an
            agent context; keep True unless you want the user to hit
            Enter in the Badger GUI manually.

    Returns on success: { ok: True, pid, log_path, command, mode }
    Returns on sandbox rejection: { ok: False, error: str }

    This tool triggers real optimization runs that write to live
    control-system PVs. The caller (user via the agent) must
    explicitly approve the routine before invoking it.
    """
    return _run_routine(routine_path, headless=headless, auto_run=auto_run)


# ── Tool 6: save_routine_draft ────────────────────────────────────────

@mcp.tool()
def save_routine_draft(
    routine_dict: dict[str, Any] | str, filename: str | None = None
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


# ── Auto-tune campaign tools ──────────────────────────────────────────

@mcp.tool()
def start_campaign(
    objective: str,
    total_budget: int = 200,
    stage_budget: int = 50,
    target_objective: float | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """
    Initialize a new auto-tune campaign workspace under
    `${OTTER_ROOT}/_agent_data/auto_tune/<campaign_id>/`. Returns the
    campaign's meta dict including `campaign_id` — pass that ID to all
    subsequent campaign tools.

    Budgets are in *evaluations* (Badger optimization steps), not wall-
    clock. `stage_budget` caps a single stage (one knob subset, possibly
    spread across multiple rounds with widened ranges).
    """
    return _start_campaign(
        objective=objective,
        total_budget=total_budget,
        stage_budget=stage_budget,
        target_objective=target_objective,
        notes=notes,
    )


@mcp.tool()
def run_routine_live(routine_path: str, campaign_id: str) -> dict[str, Any]:
    """
    Launch (or update) the Badger GUI for the given campaign.

    Round 1: copies the routine into the campaign's current.yaml and
    spawns `badger run --gui --auto-run --watch-routine current.yaml`.
    Round 2+: overwrites current.yaml — the GUI's file watcher detects
    the change, stops the previous routine, and starts the new one in
    the SAME window. No new GUI process.

    Returns { ok, campaign_id, current_routine, live_log, pid,
              spawned_now, round_index }.

    The agent then polls `poll_run(campaign_id)` to watch evaluations
    stream into the live JSONL log.
    """
    return _run_routine_live(routine_path=routine_path, campaign_id=campaign_id)


@mcp.tool()
def poll_run(campaign_id: str, since_iter: int = 0) -> dict[str, Any]:
    """
    Return new evaluations since `since_iter` plus a summary of the
    Badger process status.

    Returns {ok, status: "running"|"stopped"|"idle", n_total, new_rows,
            best, evals_since_best}. Each evaluation row carries the
    knob values, objectives, constraints, observables, timestamp, and
    `is_optimal` flag emitted by Badger.

    Use `evals_since_best` to drive convergence decisions; `is_optimal`
    flips True only when a new best is found.
    """
    return _poll_run(campaign_id=campaign_id, since_iter=since_iter)


@mcp.tool()
def control_run(campaign_id: str, action: str = "stop") -> dict[str, Any]:
    """
    Control the campaign's Badger GUI process.

    action="stop"  (DEFAULT, use between rounds)
        Graceful stop of the current optimization run. The GUI window
        STAYS OPEN and its UI flips to "Stopped" so the user can see
        the final state of the round. The next `run_routine_live` call
        will swap a new routine into the SAME window.

    action="close"  (use at end-of-campaign, or to abandon)
        SIGTERM the Badger GUI process; the window closes. The agent
        normally only calls this when the campaign is done.

    Returns { ok, status, pid, ...}.
    """
    return _control_run(campaign_id=campaign_id, action=action)


@mcp.tool()
def get_best_point(campaign_id: str) -> dict[str, Any]:
    """
    Return the best evaluation seen in the campaign's live log:
    { vars: {pv: value}, objectives: {name: value}, iteration, timestamp,
      is_optimal }. Use this to seed `initial_points` in the next
    round's routine.
    """
    return _get_best_point(campaign_id=campaign_id)


@mcp.tool()
def check_knob_boundaries(
    campaign_id: str, tolerance: float = 0.05
) -> dict[str, Any]:
    """
    For each variable in the campaign's current routine, report whether
    the best value sits within `tolerance × (hi - lo)` of either bound.

    Returns {any_at_boundary, knobs: [{pv, best, lo, hi, at_low, at_high,
            suggested_range}]}. `suggested_range` is centered on the
    best value with the same width — use it as a starting point for the
    next round's variable range when a knob hit its boundary.
    """
    return _check_knob_boundaries(campaign_id=campaign_id, tolerance=tolerance)


@mcp.tool()
def rank_knobs_by_impact(
    objective: str,
    beamline: str | None = None,
    env: str | None = None,
    top_k: int = 20,
) -> dict[str, Any]:
    """
    Mine the archive index for the historical impact of each knob on
    the given objective. Returns the top_k knobs ordered by impact
    score, each with the median (lo, hi) range seen historically.

    Score (v1, intentionally simple): for each past run targeting this
    objective, the absolute initial-to-final objective gain is
    attributed equally across all variables that run tuned. Aggregated
    across runs. Knobs that show up often in high-gain runs win.

    Use the returned ordering to plan which knob subsets to tune in
    sequence in an auto-tune campaign.
    """
    return _rank_knobs_by_impact(
        archive=archive(),
        objective=objective,
        beamline=beamline,
        env=env,
        top_k=top_k,
    )


if __name__ == "__main__":
    # show_banner=False — Claude Code 2.1.140+ is strict about non-JSON
    # output on stdio (MCP transport). FastMCP's default startup banner
    # gets printed to stdout, which breaks JSON-RPC parsing and causes
    # Claude Code to silently drop the server.
    mcp.run(show_banner=False)

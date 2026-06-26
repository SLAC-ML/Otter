#!/usr/bin/env python3
"""
FACET env_worker — long-lived subprocess that owns one Badger
`Environment(interface=Interface())` for the duration of a campaign.

Launched by `campaign.start_campaign()`. Reads JSON-line commands
from `${FACET_CAMPAIGN_DIR}/cmd.fifo` and dispatches each to the
matching stage callable in `stage_dispatch.STAGES`. Per-stage:

  - Writes `command.json` (done by the caller before sending the cmd)
  - Tees per-evaluation rows into `<stage_dir>/live.jsonl`
  - Saves the Xopt dump into `<stage_dir>/` (the stage script does this)
  - Writes `<stage_dir>/result.json` with summary
  - Drops `<stage_dir>/done.flag` last, after result.json is fsynced

If the stage raises, result.json captures the traceback and `ok=false`.

Stops on SIGTERM. The Environment is instantiated lazily on the first
stage (so the worker boots fast and the user sees clear errors if the
Environment fails to import/instantiate).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

# Configure logging to stderr so the parent's worker.log captures it.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("facet.env_worker")


# ── Environment singleton ─────────────────────────────────────────────

_env = None


def _get_env():
    """Lazily instantiate the Badger inj_emit Environment."""
    global _env
    if _env is not None:
        return _env

    badger_resources = os.environ.get("BADGER_RESOURCES")
    if not badger_resources:
        raise RuntimeError("BADGER_RESOURCES is not set in worker environment")

    # rroussel's inj_emit/__init__.py does
    #   `from local_image_projection_fit import ImageProjectionFit`
    # without `from .` — so we add the inj_emit dir itself to sys.path.
    inj_emit_dir = (
        Path(badger_resources)
        / "facet" / "plugins" / "environments" / "inj_emit"
    )
    if not inj_emit_dir.is_dir():
        raise RuntimeError(f"inj_emit plugin dir missing: {inj_emit_dir}")
    if str(inj_emit_dir) not in sys.path:
        sys.path.insert(0, str(inj_emit_dir))

    # The plugin path: ${BADGER_RESOURCES}/facet on sys.path so the
    # `from plugins.environments.inj_emit import Environment` import works.
    plugin_root = Path(badger_resources) / "facet"
    if str(plugin_root) not in sys.path:
        sys.path.insert(0, str(plugin_root))

    # ${BADGER_RESOURCES} on sys.path so `from base.emittance import ...`
    # (referenced inside inj_emit/__init__.py) resolves.
    if badger_resources not in sys.path:
        sys.path.insert(0, badger_resources)

    logger.info("Importing inj_emit Environment + EPICS Interface ...")
    from plugins.environments.inj_emit import Environment  # type: ignore
    from plugins.interfaces.epics import Interface         # type: ignore

    logger.info("Instantiating Environment(interface=Interface()) ...")
    _env = Environment(interface=Interface())
    logger.info("Environment ready. variables=%d", len(_env.variables))
    return _env


# ── Stage runner ──────────────────────────────────────────────────────


def _emit_live_log(stage_dir: Path, row: dict[str, Any]) -> None:
    try:
        with open(stage_dir / "live.jsonl", "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
    except Exception as exc:
        logger.debug("live.jsonl write failed: %s", exc)


def _run_stage(cmd: dict[str, Any]) -> None:
    stage_name = cmd["stage_name"]
    stage_dir = Path(cmd["stage_dir"])
    params = cmd.get("params") or {}
    started_at = datetime.now().isoformat()
    t0 = time.time()

    # Import the dispatch table lazily so we don't blow up the worker
    # at startup if facet/* imports fail — we want the failure to land
    # in the stage's result.json, not block the whole campaign.
    try:
        from stage_dispatch import STAGES
    except Exception as exc:
        _write_result(stage_dir, {
            "ok": False,
            "stage_name": stage_name,
            "error": f"stage_dispatch import failed: {exc}",
            "traceback": traceback.format_exc(),
            "started_at": started_at,
            "elapsed_s": time.time() - t0,
        })
        _drop_done(stage_dir)
        return

    fn = STAGES.get(stage_name)
    if fn is None:
        _write_result(stage_dir, {
            "ok": False,
            "stage_name": stage_name,
            "error": f"unknown stage '{stage_name}' (known: {sorted(STAGES)})",
            "started_at": started_at,
            "elapsed_s": time.time() - t0,
        })
        _drop_done(stage_dir)
        return

    logger.info("=== stage %s started ===  dir=%s", stage_name, stage_dir)
    try:
        env = _get_env()
    except Exception as exc:
        _write_result(stage_dir, {
            "ok": False,
            "stage_name": stage_name,
            "error": f"environment init failed: {exc}",
            "traceback": traceback.format_exc(),
            "started_at": started_at,
            "elapsed_s": time.time() - t0,
        })
        _drop_done(stage_dir)
        return

    try:
        best_inputs, best_metric, dump_path, extras = fn(env, stage_dir, params)
        result = {
            "ok": True,
            "stage_name": stage_name,
            "best_inputs": best_inputs,
            "best_metric": best_metric,
            "dump_path": str(dump_path) if dump_path else None,
            "extras": extras or {},
            "started_at": started_at,
            "elapsed_s": time.time() - t0,
        }
        logger.info(
            "=== stage %s ok ===  metric=%s  elapsed=%.1fs",
            stage_name, best_metric, result["elapsed_s"],
        )
    except Exception as exc:
        result = {
            "ok": False,
            "stage_name": stage_name,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "started_at": started_at,
            "elapsed_s": time.time() - t0,
        }
        logger.exception("=== stage %s FAILED ===", stage_name)

    _write_result(stage_dir, result)
    _drop_done(stage_dir)


def _write_result(stage_dir: Path, result: dict[str, Any]) -> None:
    # Atomic-ish: write to .tmp then rename.
    p = stage_dir / "result.json.tmp"
    p.write_text(json.dumps(result, indent=2, default=str))
    p.rename(stage_dir / "result.json")


def _drop_done(stage_dir: Path) -> None:
    (stage_dir / "done.flag").write_text(datetime.now().isoformat())


# ── Main loop ─────────────────────────────────────────────────────────


_RUNNING = True


def _on_signal(signum, _frame):
    global _RUNNING
    logger.info("received signal %s — shutting down", signum)
    _RUNNING = False


def main() -> int:
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    campaign_dir = os.environ.get("FACET_CAMPAIGN_DIR")
    if not campaign_dir:
        logger.error("FACET_CAMPAIGN_DIR not set; refusing to start")
        return 2
    cd = Path(campaign_dir)
    fifo = cd / "cmd.fifo"
    if not fifo.is_fifo():
        logger.error("cmd.fifo missing or not a fifo: %s", fifo)
        return 2

    logger.info("env_worker up. campaign=%s pid=%s", cd.name, os.getpid())
    logger.info("waiting for commands on %s", fifo)

    # Read JSON-line commands until SIGTERM. Each `open(fifo, 'r')` blocks
    # until a writer connects, so we wrap in a loop and re-open on EOF.
    while _RUNNING:
        try:
            with open(fifo, "r") as f:
                for line in f:
                    if not _RUNNING:
                        break
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        cmd = json.loads(line)
                    except Exception as exc:
                        logger.error("bad json on fifo: %s | %r", exc, line)
                        continue
                    _run_stage(cmd)
        except Exception:
            logger.exception("fifo read loop crashed; sleeping then retrying")
            time.sleep(1.0)

    logger.info("env_worker shutting down cleanly")
    return 0


if __name__ == "__main__":
    sys.exit(main())

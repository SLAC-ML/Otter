#!/usr/bin/env python3
"""
FACET workflow worker — builds one inj_emit Environment and runs a verified
YAML workflow over it (verified_runner.run_workflow), streaming per-step
results to disk. Spawned by workflow.start_workflow.

Reads:
  FACET_WORKFLOW_DIR   — the workspace holding workflow.yaml; results land here.
  BADGER_RESOURCES     — the facet-resources tree (for the inj_emit Environment).

Reuses env_worker._get_env() for the (proven) env build, so v1 and v2 share the
exact same Environment construction. Stops on SIGTERM; the engine restores the
pre-workflow env snapshot on a stop-triggered abort.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
from pathlib import Path

import yaml

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("facet.workflow_worker")

_STOP = False


def _on_signal(signum, _frame):
    global _STOP
    logger.info("received signal %s — will halt after the current step", signum)
    _STOP = True


def main() -> int:
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    wf_dir = os.environ.get("FACET_WORKFLOW_DIR")
    if not wf_dir:
        logger.error("FACET_WORKFLOW_DIR not set; refusing to start")
        return 2
    wf_dir = Path(wf_dir)
    wf_file = wf_dir / "workflow.yaml"
    if not wf_file.is_file():
        logger.error("workflow.yaml missing at %s", wf_file)
        return 2

    workflow = yaml.safe_load(wf_file.read_text())
    steps = workflow.get("steps") if isinstance(workflow, dict) else workflow
    logger.info("workflow loaded: %d steps", len(steps or []))

    # Build the inj_emit Environment (shared with v1's env_worker).
    try:
        from env_worker import _get_env
        logger.info("building inj_emit Environment + EPICS Interface ...")
        env = _get_env()
        logger.info("Environment ready.")
    except Exception:
        logger.exception("environment init failed — aborting workflow")
        (wf_dir / "workflow.json").write_text(
            '{"steps": [], "current": null, "error": "environment init failed"}'
        )
        (wf_dir / "done.flag").write_text("env-init-failed")
        return 1

    import verified_runner
    verified_runner.run_workflow(
        env, workflow, wf_dir,
        should_stop=lambda: _STOP,
        log=lambda *a: logger.info(" ".join(str(x) for x in a)),
    )

    (wf_dir / "done.flag").write_text("done")
    logger.info("workflow finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

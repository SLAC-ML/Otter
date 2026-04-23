"""
Subprocess helper: build a facility-specific Badger settings file
rooted at ${BADGER_RESOURCES_ROOT}/<facility>/plugins, call
init_settings() with it, then validate the routine dict piped on
stdin and dump the result to the given destination.

Usage:
    python validate_and_dump.py <facility_name> <dest.yaml>
    # routine dict JSON on stdin

Env:
    BADGER_RESOURCES_ROOT   — mirror of badger/resources on this host
                              (default: /home/physics/badger/resources)
    BADGER_ARCHIVE_ROOT     — archive root (default: /home/physics/badger/archive)

Why not point directly at the shipped facility/config.yaml? Those files
hardcode ACR paths and break on dev hosts (iana) where the archive and
resources live elsewhere. Building the settings from env vars keeps
this cross-host portable.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path


def _build_settings(facility: str) -> dict:
    resources = Path(os.environ.get("BADGER_RESOURCES_ROOT", "/home/physics/badger/resources"))
    archive = os.environ.get("BADGER_ARCHIVE_ROOT", "/home/physics/badger/archive")
    plugin_root = resources / facility / "plugins"
    # Use a subdir of archive for this facility if it exists
    fac_archive = Path(archive) / facility
    archive_value = str(fac_archive) if fac_archive.is_dir() else archive

    def _ensure(path: str) -> str:
        Path(path).mkdir(parents=True, exist_ok=True)
        return path

    return {
        "BADGER_PLUGIN_ROOT": {
            "value": str(plugin_root),
            "is_path": True,
            "display_name": "plugin root",
            "description": "Otter: per-facility plugin root",
        },
        "BADGER_ARCHIVE_ROOT": {
            "value": archive_value,
            "is_path": True,
            "display_name": "archive root",
            "description": "Otter: archive root",
        },
        "BADGER_LOGBOOK_ROOT": {
            "value": _ensure(f"/tmp/otter-badger-logbook-{facility}"),
            "is_path": True,
            "display_name": "logbook root",
            "description": "Otter: unused",
        },
        "BADGER_TEMPLATE_ROOT": {
            "value": _ensure(f"/tmp/otter-badger-templates-{facility}"),
            "is_path": True,
            "display_name": "template root",
            "description": "Otter: unused",
        },
        "BADGER_DB_ROOT": {
            "value": _ensure(f"/tmp/otter-badger-db-{facility}"),
            "is_path": True,
            "display_name": "db root",
            "description": "Otter: unused",
        },
        "BADGER_LOG_DIRECTORY": {
            "value": _ensure(f"/tmp/otter-badger-logs-{facility}"),
            "is_path": True,
            "display_name": "log directory",
            "description": "Otter: unused",
        },
    }


def main() -> int:
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} <facility_name> <dest.yaml>", file=sys.stderr)
        return 2
    facility, dest = sys.argv[1], sys.argv[2]

    # Write a temp settings file and point init_settings at it BEFORE
    # importing badger.factory (which reads config at module-import time).
    import yaml
    settings = _build_settings(facility)
    plugin_root = settings["BADGER_PLUGIN_ROOT"]["value"]
    if not Path(plugin_root).is_dir():
        print(
            f"plugin root not found: {plugin_root} "
            f"(is BADGER_RESOURCES_ROOT set correctly?)",
            file=sys.stderr,
        )
        return 3

    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix=f"otter-badger-{facility}-", delete=False
    ) as fp:
        yaml.safe_dump(settings, fp)
        cfg_path = fp.name

    from badger.settings import init_settings
    init_settings(cfg_path)

    from badger.routine import Routine

    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError as exc:
        print(f"stdin is not valid JSON: {exc}", file=sys.stderr)
        return 4

    try:
        routine = Routine.model_validate(payload)
    except Exception as exc:
        print(f"{exc}", file=sys.stderr)
        return 5

    try:
        routine.dump(dest)
    except Exception as exc:
        print(f"dump failed: {exc}", file=sys.stderr)
        return 6

    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

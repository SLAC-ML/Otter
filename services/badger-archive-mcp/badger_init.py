"""
Programmatic Badger settings init for the Otter MCP server.

Badger reads its config from ~/.config/Badger/config.yaml at import time
(in `badger.factory`). Otter doesn't want to depend on or pollute the
user's home Badger config, so we write a temp config pointing at our
local mirrors and call `init_settings(that_path)` BEFORE importing any
`badger.factory` / `badger.routine` symbols.

Env vars consulted:
    BADGER_PLUGIN_ROOT   — directory containing env plugins
                           (default: AgenticOpt/badger-resources/dev/plugins)
    BADGER_ARCHIVE_ROOT  — historical run archive
                           (default: AgenticOpt/badger-archive)

Import this module FIRST in any other module that touches badger.routine
or badger.factory. Subsequent imports reuse the singleton.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import yaml

DEFAULT_PLUGIN_ROOT = "/sdf/group/mli/zhezhang/AgenticOpt/badger-resources/dev/plugins"
DEFAULT_ARCHIVE_ROOT = "/sdf/group/mli/zhezhang/AgenticOpt/badger-archive"

PLUGIN_ROOT = os.environ.get("BADGER_PLUGIN_ROOT") or DEFAULT_PLUGIN_ROOT
ARCHIVE_ROOT = os.environ.get("BADGER_ARCHIVE_ROOT") or DEFAULT_ARCHIVE_ROOT


def _ensure_dir(path: str) -> str:
    Path(path).mkdir(parents=True, exist_ok=True)
    return path


def _build_config() -> dict:
    return {
        "BADGER_PLUGIN_ROOT": {
            "value": PLUGIN_ROOT,
            "is_path": True,
            "display_name": "plugin root",
            "description": "Directory containing env plugins (Otter)",
        },
        "BADGER_ARCHIVE_ROOT": {
            "value": ARCHIVE_ROOT,
            "is_path": True,
            "display_name": "archive root",
            "description": "Historical run archive (Otter)",
        },
        "BADGER_LOGBOOK_ROOT": {
            "value": _ensure_dir("/tmp/otter-badger-logbook"),
            "is_path": True,
            "display_name": "logbook root",
            "description": "Logbook output (Otter, unused)",
        },
        "BADGER_TEMPLATE_ROOT": {
            "value": _ensure_dir("/tmp/otter-badger-templates"),
            "is_path": True,
            "display_name": "template root",
            "description": "Routine templates (Otter, unused)",
        },
        "BADGER_DB_ROOT": {
            "value": _ensure_dir("/tmp/otter-badger-db"),
            "is_path": True,
            "display_name": "db root",
            "description": "Routine DB (Otter, unused)",
        },
        "BADGER_LOG_DIRECTORY": {
            "value": _ensure_dir("/tmp/otter-badger-logs"),
            "is_path": True,
            "display_name": "log directory",
            "description": "Daily log files (Otter, unused)",
        },
    }


def _write_config_file() -> str:
    fp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".yaml", prefix="otter-badger-", delete=False
    )
    yaml.safe_dump(_build_config(), fp)
    fp.close()
    return fp.name


_initialized = False


def init() -> None:
    """Idempotent — calls init_settings(custom_config) on first call."""
    global _initialized
    if _initialized:
        return
    config_path = _write_config_file()
    from badger.settings import init_settings
    init_settings(config_path)
    _initialized = True


init()

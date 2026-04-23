"""
Badger environment file walker + loader.

Reads env files from the Otter-local resources mirror at
$BADGER_RESOURCES_ROOT (default: AgenticOpt/badger-resources/), which
mirrors lcls-srv01:/home/physics/badger/resources/.

Layout: <facility>/plugins/environments/<env_name>/__init__.py
where each module defines `class Environment(...)` with at least:
    name = "<env_name>"
    variables: dict[str, list[float]]   # pv -> [min, max]   (soft bounds)
    observables: list[str]
and methods get_variables / get_observables / get_bounds.

We use importlib for env discovery + bounds extraction so we don't
need Badger's plugin-singleton machinery (which only points at one
facility at a time). Hardware bounds (.DRVL/.DRVH) come from
live_machine.py — env files only carry the Badger-side soft bounds.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

DEFAULT_RESOURCES_ROOT = "/sdf/group/mli/zhezhang/AgenticOpt/badger-resources"
RESOURCES_ROOT = Path(os.environ.get("BADGER_RESOURCES_ROOT") or DEFAULT_RESOURCES_ROOT)


def _env_dirs() -> list[Path]:
    """Return all <facility>/plugins/environments/<name>/ directories."""
    if not RESOURCES_ROOT.exists():
        return []
    out: list[Path] = []
    for facility in RESOURCES_ROOT.iterdir():
        envs_dir = facility / "plugins" / "environments"
        if not envs_dir.is_dir():
            continue
        for env_dir in envs_dir.iterdir():
            if env_dir.is_dir() and (env_dir / "__init__.py").exists():
                out.append(env_dir)
    return out


def list_environments() -> list[dict[str, Any]]:
    """Walk the resources mirror and list every env plugin found."""
    rows: list[dict[str, Any]] = []
    for env_dir in _env_dirs():
        facility = env_dir.parent.parent.parent.name
        name = env_dir.name
        init_path = env_dir / "__init__.py"
        docstring = _first_docstring_line(init_path)
        rows.append(
            {
                "name": name,
                "facility": facility,
                "path": str(init_path),
                "docstring": docstring,
            }
        )
    rows.sort(key=lambda r: (r["facility"], r["name"]))
    return rows


def _first_docstring_line(path: Path) -> str:
    try:
        text = path.read_text()
    except Exception:
        return ""
    for q in ('"""', "'''"):
        i = text.find(q)
        if i == -1:
            continue
        j = text.find(q, i + 3)
        if j == -1:
            continue
        doc = text[i + 3 : j].strip()
        return doc.splitlines()[0] if doc else ""
    return ""


def _find_env_dir(env_name: str, facility: str | None = None) -> Path | None:
    for env_dir in _env_dirs():
        if env_dir.name != env_name:
            continue
        if facility and env_dir.parent.parent.parent.name != facility:
            continue
        return env_dir
    return None


def find_facility_config(env_name: str) -> tuple[str, str] | None:
    """
    Locate the Badger facility config.yaml that owns `env_name`.

    Returns (facility_name, config_yaml_path) or None if no facility
    has both the env plugin AND a config.yaml file.

    Badger convention: each facility dir under resources/ has
      - plugins/environments/<env>/__init__.py
      - config.yaml   (with BADGER_PLUGIN_ROOT = <this facility>/plugins)
    Pointing Badger at the right config.yaml via `-cf` (CLI) or
    `init_settings(path)` (Python) makes the env discoverable.
    """
    env_dir = _find_env_dir(env_name)
    if env_dir is None:
        return None
    facility_dir = env_dir.parent.parent.parent
    config = facility_dir / "config.yaml"
    if not config.is_file():
        return None
    return facility_dir.name, str(config)


def _import_env_module(env_dir: Path):
    """Import the env's __init__.py as a uniquely-named module."""
    facility = env_dir.parent.parent.parent.name
    base_root = env_dir.parent.parent.parent.parent  # /resources
    # Add resources/<facility>/ AND its 'base' subtree to sys.path so
    # relative imports like `from base.sphere import ...` resolve.
    for p in (str(base_root / facility), str(base_root)):
        if p not in sys.path:
            sys.path.insert(0, p)

    mod_name = f"otter_badger_env_{facility}_{env_dir.name}"
    init_path = env_dir / "__init__.py"
    spec = importlib.util.spec_from_file_location(
        mod_name, str(init_path), submodule_search_locations=[str(env_dir)]
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load env spec for {env_dir}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


def load_environment_bounds(
    env_name: str, facility: str | None = None
) -> dict[str, Any]:
    """
    Load an env plugin and return its soft bounds + observable names.

    Returned shape:
        {
          "name": "<env_name>",
          "facility": "<facility>",
          "knobs": { "<pv>": [min, max], ... },   # env-file soft bounds
          "observables": ["<obs>", ...],
          "has_get_bounds": bool,                 # can read hardware bounds at runtime
        }

    Env file `variables` may use `[]` to mean "no env-level soft bound"
    — those PVs are still listed but their value is `[]`, signalling
    the caller should fall back to hardware bounds (.DRVL/.DRVH).
    """
    env_dir = _find_env_dir(env_name, facility)
    if env_dir is None:
        raise FileNotFoundError(
            f"Environment '{env_name}' not found"
            + (f" in facility '{facility}'" if facility else "")
            + f" under {RESOURCES_ROOT}"
        )

    module = _import_env_module(env_dir)
    env_class = getattr(module, "Environment", None)
    if env_class is None:
        raise AttributeError(f"{env_dir}/__init__.py defines no class named 'Environment'")

    variables = getattr(env_class, "variables", {}) or {}
    observables = getattr(env_class, "observables", []) or []
    has_get_bounds = callable(getattr(env_class, "get_bounds", None))

    knobs = {k: list(v) if v else [] for k, v in variables.items()}

    return {
        "name": env_name,
        "facility": env_dir.parent.parent.parent.name,
        "knobs": knobs,
        "observables": list(observables),
        "has_get_bounds": has_get_bounds,
    }

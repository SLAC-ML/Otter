"""
Badger Archive Data Source — standalone (no Osprey deps).

Ported from Otter-legacy/src/otter/data_sources/badger_archive.py. Walks
the archive tree, builds a cached index of run metadata, and answers
filter queries against it.

Archive layout on disk:
    <archive_root>/<beamline>/YYYY/YYYY-MM/YYYY-MM-DD/<env>-YYYY-MM-DD-HHMMSS.yaml

Cache is written to <archive_root>/.otter_index.json (version 2.0).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import yaml

logger = logging.getLogger(__name__)

INDEX_VERSION = "2.0"
INDEX_FILENAME = ".otter_index.json"

# Auto-refresh throttle: skip auto-refresh if last one ran this recently.
# Explicit refresh_archive(force=True) ignores this.
AUTO_REFRESH_MIN_INTERVAL_SEC = 10.0


def extract_timestamp_from_filename(filename: str) -> datetime | None:
    """Parse YYYY-MM-DD-HHMMSS timestamp from a Badger run filename."""
    try:
        name = filename.removesuffix(".yaml")
        parts = name.split("-")
        if len(parts) < 5:
            return None
        year, month, day, hms = parts[-4], parts[-3], parts[-2], parts[-1]
        return datetime(int(year), int(month), int(day), int(hms[:2]), int(hms[2:4]), int(hms[4:6]))
    except (ValueError, IndexError):
        return None


class BadgerArchiveDataSource:
    """Read-only view of the Badger run archive with a cached metadata index."""

    def __init__(
        self,
        archive_root: str | os.PathLike[str],
        use_cache: bool = True,
        progress_callback: Callable[[int, int, str], None] | None = None,
    ):
        self.archive_root = Path(archive_root)
        if not self.archive_root.exists():
            raise FileNotFoundError(f"Badger archive root not found: {archive_root}")
        if not self.archive_root.is_dir():
            raise NotADirectoryError(f"Badger archive root is not a directory: {archive_root}")

        self.index: dict[str, Any] | None = None
        self._last_refresh_ts: float = 0.0
        if use_cache:
            self.index = self._load_cache()
        if self.index is None:
            logger.info("Building fresh archive index (may take a few minutes)")
            self.index = self._build_index(progress_callback=progress_callback)
            if use_cache:
                self._save_cache(self.index)
        self._last_refresh_ts = time.monotonic()

    def health_check(self) -> bool:
        try:
            list(self.archive_root.iterdir())
            return True
        except Exception:
            return False

    def _cache_path(self) -> Path:
        return self.archive_root / INDEX_FILENAME

    def _save_cache(self, index: dict[str, Any]) -> None:
        try:
            with open(self._cache_path(), "w") as f:
                json.dump(index, f, indent=2)
            logger.info("Saved index cache (%d runs)", index.get("total_runs", 0))
        except Exception as exc:
            logger.error("Failed to save cache: %s", exc)

    def _load_cache(self) -> dict[str, Any] | None:
        try:
            with open(self._cache_path()) as f:
                index = json.load(f)
            if index.get("version") != INDEX_VERSION:
                logger.info("Cache version mismatch, rebuilding")
                return None
            logger.info("Loaded cached index (%d runs)", index.get("total_runs", 0))
            return index
        except FileNotFoundError:
            return None
        except Exception as exc:
            logger.error("Failed to load cache: %s", exc)
            return None

    def _walk_yaml_files(self) -> list[Path]:
        """Enumerate every run YAML under the archive root."""
        all_files: list[Path] = []
        for beamline_dir in self.archive_root.iterdir():
            if not beamline_dir.is_dir() or beamline_dir.name.startswith("."):
                continue
            for root, dirs, files in os.walk(beamline_dir):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for filename in files:
                    if filename.endswith(".yaml") and not filename.startswith("."):
                        all_files.append(Path(root) / filename)
        return all_files

    def _build_index(
        self, progress_callback: Callable[[int, int, str], None] | None = None
    ) -> dict[str, Any]:
        index: dict[str, Any] = {
            "version": INDEX_VERSION,
            "created_at": datetime.now().isoformat(),
            "runs": [],
        }

        all_files = self._walk_yaml_files()

        total = len(all_files)
        if progress_callback:
            progress_callback(0, total, "start")

        for i, file_path in enumerate(all_files):
            try:
                rel_path = str(file_path.relative_to(self.archive_root))
                metadata = self._parse_run_file(rel_path)
                index["runs"].append(self._metadata_to_index_row(rel_path, metadata))
            except Exception as exc:
                logger.warning("Failed to index %s: %s", file_path, exc)
                continue
            if progress_callback and (i % 50 == 0 or i + 1 == total):
                progress_callback(i + 1, total, str(file_path))

        index["runs"].sort(key=lambda r: r["timestamp"], reverse=True)
        index["total_runs"] = len(index["runs"])
        logger.info("Built index with %d runs", index["total_runs"])
        return index

    @staticmethod
    def _metadata_to_index_row(rel_path: str, metadata: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_filename": rel_path,
            "timestamp": metadata["timestamp"].isoformat(),
            "run_name": metadata["name"],
            "beamline": metadata["beamline"],
            "badger_environment": metadata["badger_environment"],
            "algorithm": metadata["algorithm"],
            "variables": metadata["variables"],
            "objectives": metadata["objectives"],
            "constraints": metadata.get("constraints", []),
            "num_evaluations": metadata["num_evaluations"],
            "initial_objective_values": metadata.get("initial_values"),
            "min_objective_values": metadata.get("min_values"),
            "max_objective_values": metadata.get("max_values"),
            "final_objective_values": metadata.get("final_values"),
            "description": metadata.get("description", ""),
            "tags": metadata.get("tags"),
            "environment_params": metadata.get("environment_params", {}),
            "generator_config": metadata.get("generator_config", {}),
            "badger_version": metadata.get("badger_version"),
            "xopt_version": metadata.get("xopt_version"),
            "num_initial_points": metadata.get("num_initial_points", 0),
            "best_evaluation": metadata.get("best_evaluation"),
            "worst_evaluation": metadata.get("worst_evaluation"),
            "final_evaluation": metadata.get("final_evaluation"),
        }

    def _parse_run_file(self, rel_path: str) -> dict[str, Any]:
        full_path = self.archive_root / rel_path
        with open(full_path) as f:
            run_data = yaml.safe_load(f)

        metadata: dict[str, Any] = {
            "name": run_data.get("name", "Unknown"),
            "badger_environment": run_data.get("environment", {}).get("name", "Unknown"),
            "algorithm": run_data.get("generator", {}).get("name", "Unknown"),
            "description": run_data.get("description", ""),
            "tags": run_data.get("tags"),
            "beamline": Path(rel_path).parts[0] if rel_path else "Unknown",
        }

        ts = extract_timestamp_from_filename(Path(rel_path).name)
        metadata["timestamp"] = ts or datetime.fromtimestamp(full_path.stat().st_mtime)

        vocs = run_data.get("vocs", {}) or {}
        metadata["variables"] = [{k: v} for k, v in (vocs.get("variables") or {}).items()]
        metadata["objectives"] = [{k: v} for k, v in (vocs.get("objectives") or {}).items()]
        metadata["constraints"] = [{k: v} for k, v in (vocs.get("constraints") or {}).items()]

        data = run_data.get("data", {}) or {}
        metadata["num_evaluations"] = 0
        metadata["initial_values"] = None
        metadata["min_values"] = None
        metadata["max_values"] = None
        metadata["final_values"] = None

        if data and metadata["objectives"]:
            first_obj = next(iter(metadata["objectives"][0]))
            obj_data = data.get(first_obj, {})
            n = len(obj_data)
            metadata["num_evaluations"] = n
            if n > 0:
                metadata["initial_values"] = {}
                metadata["min_values"] = {}
                metadata["max_values"] = {}
                metadata["final_values"] = {}
                for obj_dict in metadata["objectives"]:
                    obj = next(iter(obj_dict))
                    if obj not in data:
                        continue
                    col = data[obj]
                    values = [col[str(i)] for i in range(n) if str(i) in col]
                    numeric = [v for v in values if isinstance(v, (int, float))]
                    if values:
                        metadata["initial_values"][obj] = values[0]
                        metadata["final_values"][obj] = values[-1]
                    if numeric:
                        metadata["min_values"][obj] = min(numeric)
                        metadata["max_values"][obj] = max(numeric)

        metadata["environment_params"] = run_data.get("environment", {}).get("params") or {}
        metadata["generator_config"] = run_data.get("generator") or {}
        metadata["badger_version"] = run_data.get("badger_version")
        metadata["xopt_version"] = run_data.get("xopt_version")

        metadata.update(self._extract_key_evaluations(run_data, metadata["objectives"]))
        return metadata

    @staticmethod
    def _extract_key_evaluations(
        run_data: dict[str, Any], objectives: list[dict[str, str]]
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "num_initial_points": 0,
            "best_evaluation": None,
            "worst_evaluation": None,
            "final_evaluation": None,
        }
        data = run_data.get("data", {}) or {}
        if not data or not objectives:
            return out

        initial_points = run_data.get("initial_points", {}) or {}
        if initial_points:
            first_var = next(iter(initial_points), None)
            if first_var:
                out["num_initial_points"] = len(initial_points[first_var])

        primary = next(iter(objectives[0]))
        direction = objectives[0][primary]
        if primary not in data:
            return out
        col = data[primary]
        n = len(col)
        if n == 0:
            return out

        evals: list[dict[str, Any]] = []
        for i in range(n):
            values = {}
            for obj_dict in objectives:
                obj = next(iter(obj_dict))
                if obj in data and str(i) in data[obj]:
                    values[obj] = data[obj][str(i)]
            if values:
                evals.append({"iteration": i, "values": values})

        better = (lambda a, b: a > b) if direction == "MAXIMIZE" else (lambda a, b: a < b)
        best = worst = None
        for e in evals:
            v = e["values"].get(primary)
            if v is None:
                continue
            if best is None or better(v, best["values"][primary]):
                best = e
            if worst is None or better(worst["values"][primary], v):
                worst = e

        out["best_evaluation"] = best
        out["worst_evaluation"] = worst
        out["final_evaluation"] = evals[-1] if evals else None
        return out

    # ---- Incremental refresh ----

    def refresh(self, force: bool = False) -> dict[str, Any]:
        """
        Scan the archive for new/removed runs and update the in-memory
        index. Cheap enough to call on every search when throttled —
        walking the dir tree and diffing against the existing index is
        sub-second for ~1k runs; only new files are parsed.

        Args:
            force: if False (default), skip if called within
                AUTO_REFRESH_MIN_INTERVAL_SEC of the last refresh.

        Returns: {scanned, new, removed, skipped?}
        """
        if not self.index:
            return {"scanned": 0, "new": 0, "removed": 0, "skipped": "no_index"}

        now = time.monotonic()
        if not force and (now - self._last_refresh_ts) < AUTO_REFRESH_MIN_INTERVAL_SEC:
            return {"scanned": 0, "new": 0, "removed": 0, "skipped": "throttled"}
        self._last_refresh_ts = now

        on_disk = {
            str(p.relative_to(self.archive_root)) for p in self._walk_yaml_files()
        }
        existing = {r["run_filename"] for r in self.index["runs"]}

        new_paths = on_disk - existing
        removed_paths = existing - on_disk

        added = 0
        for rel in new_paths:
            try:
                metadata = self._parse_run_file(rel)
                self.index["runs"].append(
                    self._metadata_to_index_row(rel, metadata)
                )
                added += 1
            except Exception as exc:
                logger.warning("refresh: failed to index %s: %s", rel, exc)

        if removed_paths:
            self.index["runs"] = [
                r for r in self.index["runs"]
                if r["run_filename"] not in removed_paths
            ]

        if added or removed_paths:
            self.index["runs"].sort(key=lambda r: r["timestamp"], reverse=True)
            self.index["total_runs"] = len(self.index["runs"])
            self._save_cache(self.index)

        return {
            "scanned": len(on_disk),
            "new": added,
            "removed": len(removed_paths),
        }

    # ---- Query API (used by MCP tools) ----

    def list_runs(
        self,
        time_range: dict[str, str] | None = None,
        limit: int | None = None,
        beamline: str | None = None,
        algorithm: str | None = None,
        badger_environment: str | None = None,
        objective: str | None = None,
        sort_order: str = "newest_first",
    ) -> list[dict[str, Any]]:
        """Filter the index and return a list of RunMeta records."""
        if not self.index:
            return []
        rows = list(self.index["runs"])  # already newest_first
        if time_range:
            start = time_range.get("start")
            end = time_range.get("end")
            rows = [
                r for r in rows
                if (not start or r["timestamp"] >= start)
                and (not end or r["timestamp"] <= end)
            ]
        if beamline:
            rows = [r for r in rows if r["beamline"] == beamline]
        if algorithm:
            rows = [r for r in rows if r["algorithm"] == algorithm]
        if badger_environment:
            rows = [r for r in rows if r["badger_environment"] == badger_environment]
        if objective:
            rows = [r for r in rows if any(objective in o for o in r["objectives"])]
        if sort_order == "oldest_first":
            rows.reverse()
        if limit is not None:
            rows = rows[:limit]
        return rows

    def search_runs(
        self,
        query: str | None = None,
        time_range: dict[str, str] | None = None,
        limit: int | None = 20,
        beamline: str | None = None,
        algorithm: str | None = None,
        badger_environment: str | None = None,
        objective: str | None = None,
        sort_order: str = "newest_first",
    ) -> list[dict[str, Any]]:
        """list_runs + a free-text query (matches run_name / env / algorithm)."""
        # Opportunistic incremental refresh — throttled, so each query
        # is still sub-ms on a stable archive and picks up newly-saved
        # runs without a server restart.
        try:
            self.refresh(force=False)
        except Exception as exc:
            logger.warning("search_runs: refresh skipped (%s)", exc)
        rows = self.list_runs(
            time_range=time_range,
            limit=None,
            beamline=beamline,
            algorithm=algorithm,
            badger_environment=badger_environment,
            objective=objective,
            sort_order=sort_order,
        )
        if query:
            q = query.lower()
            rows = [
                r for r in rows
                if q in r.get("run_name", "").lower()
                or q in r.get("badger_environment", "").lower()
                or q in r.get("algorithm", "").lower()
                or q in r.get("beamline", "").lower()
            ]
        if limit is not None:
            rows = rows[:limit]
        return [
            {
                "path": r["run_filename"],
                "timestamp": r["timestamp"],
                "beamline": r["beamline"],
                "env": r["badger_environment"],
                "algorithm": r["algorithm"],
                "objectives": r["objectives"],
                "num_evaluations": r["num_evaluations"],
                "final_objective_values": r.get("final_objective_values"),
            }
            for r in rows
        ]

    def extract_recipe(self, rel_path: str) -> dict[str, Any]:
        """
        Return the parts of a run YAML that inform a NEW routine, without
        the full eval `data` dict (variable columns can be huge).

        Returned keys:
            name, description, environment (name + params), generator,
            vocs, initial_point_actions, additional_variables, formulas,
            observable_formulas, vrange_limit_options, vrange_hard_limit,
            badger_version, xopt_version, objective_trend
        where `objective_trend` is the per-iteration values for objective
        columns ONLY (not variables).
        """
        full_path = self.archive_root / rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"Run file not found: {rel_path}")
        with open(full_path) as f:
            run_data = yaml.safe_load(f)

        objective_dict = (run_data.get("vocs") or {}).get("objectives") or {}
        data = run_data.get("data") or {}
        objective_trend: dict[str, list[float | None]] = {}
        for obj_name in objective_dict:
            col = data.get(obj_name) or {}
            n = len(col)
            if n:
                objective_trend[obj_name] = [col.get(str(i)) for i in range(n)]

        return {
            "name": run_data.get("name", "Unknown"),
            "description": run_data.get("description", ""),
            "environment": {
                "name": (run_data.get("environment") or {}).get("name"),
                "params": (run_data.get("environment") or {}).get("params") or {},
            },
            "generator": run_data.get("generator") or {},
            "vocs": run_data.get("vocs") or {},
            "initial_point_actions": run_data.get("initial_point_actions") or [],
            "additional_variables": run_data.get("additional_variables") or [],
            "formulas": run_data.get("formulas") or {},
            "observable_formulas": run_data.get("observable_formulas") or {},
            "vrange_limit_options": run_data.get("vrange_limit_options") or {},
            "vrange_hard_limit": run_data.get("vrange_hard_limit") or {},
            "relative_to_current": run_data.get("relative_to_current", True),
            "badger_version": run_data.get("badger_version"),
            "xopt_version": run_data.get("xopt_version"),
            "num_evaluations": len(next(iter(data.values()), {})),
            "objective_trend": objective_trend,
        }

    def load_run(self, rel_path: str) -> dict[str, Any]:
        """Return full-fidelity run metadata (parse file, don't use index row)."""
        full_path = self.archive_root / rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"Run file not found: {rel_path}")
        meta = self._parse_run_file(rel_path)
        meta["timestamp"] = meta["timestamp"].isoformat()
        return meta

    def summarise_runs(self, rel_paths: list[str]) -> dict[str, Any]:
        """Aggregate statistics across a set of runs (for analyze-runs skill)."""
        if not self.index:
            return {"count": 0}
        index_by_path = {r["run_filename"]: r for r in self.index["runs"]}
        runs = [index_by_path[p] for p in rel_paths if p in index_by_path]
        if not runs:
            return {"count": 0, "missing": rel_paths}

        algorithms = {}
        environments = {}
        total_evals = 0
        best_gains: list[float] = []

        for r in runs:
            algorithms[r["algorithm"]] = algorithms.get(r["algorithm"], 0) + 1
            environments[r["badger_environment"]] = environments.get(r["badger_environment"], 0) + 1
            total_evals += r.get("num_evaluations", 0) or 0

            init = r.get("initial_objective_values") or {}
            final = r.get("final_objective_values") or {}
            for obj, iv in init.items():
                fv = final.get(obj)
                if isinstance(iv, (int, float)) and isinstance(fv, (int, float)) and iv:
                    best_gains.append((fv - iv) / abs(iv))

        summary = {
            "count": len(runs),
            "missing": [p for p in rel_paths if p not in index_by_path],
            "total_evaluations": total_evals,
            "algorithms": algorithms,
            "environments": environments,
        }
        if best_gains:
            summary["relative_gain"] = {
                "mean": sum(best_gains) / len(best_gains),
                "min": min(best_gains),
                "max": max(best_gains),
                "n": len(best_gains),
            }
        return summary

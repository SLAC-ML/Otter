"""
Live machine PV reader with gateway support + mock fallback.

On S3DF: reads via my-control-assistant's read-only EPICS gateway
         (134.79.151.21:5065, configured via OTTER_EPICS_GATEWAY).
On ACR:  reads via direct Channel Access (OTTER_EPICS_GATEWAY="").

Falls back to mock values (within env soft bounds) on any failure
(timeout, unreachable, import error).
"""

from __future__ import annotations

import logging
import os
import random
import threading
from typing import Any

logger = logging.getLogger(__name__)

GATEWAY = os.environ.get("OTTER_EPICS_GATEWAY", "134.79.151.21:5065")

# A single caproto Context for the lifetime of the MCP server process.
# caproto's Context spawns CA broadcaster + repeater threads + sockets;
# creating a fresh one per read_live_machine call leaks them and
# eventually hangs the server (file-descriptor exhaustion / thread
# pile-up). Reusing a single Context is the documented pattern.
_CONTEXT: Any = None
_CONTEXT_LOCK = threading.Lock()


def _get_context():
    """Return the singleton caproto Context, creating it on first use.

    Env vars EPICS_CA_ADDR_LIST / EPICS_CA_AUTO_ADDR_LIST must be set
    BEFORE Context() is constructed; subsequent changes are ignored.
    """
    global _CONTEXT
    if _CONTEXT is not None:
        return _CONTEXT
    with _CONTEXT_LOCK:
        if _CONTEXT is not None:
            return _CONTEXT
        # On S3DF (gateway set), override the env vars before init.
        # On ACR (gateway empty), leave ACR's shell-configured
        # EPICS_CA_ADDR_LIST alone — overwriting it breaks real reads.
        if GATEWAY:
            os.environ["EPICS_CA_ADDR_LIST"] = GATEWAY
            os.environ["EPICS_CA_AUTO_ADDR_LIST"] = "NO"
        from caproto.threading.client import Context
        _CONTEXT = Context()
        logger.info(
            "caproto Context initialized (EPICS_CA_ADDR_LIST=%r)",
            os.environ.get("EPICS_CA_ADDR_LIST"),
        )
        return _CONTEXT


def _try_caproto_read(
    pv_names: list[str], timeout: float = 5.0
) -> dict[str, dict[str, Any]]:
    """Attempt a real EPICS read via caproto. Raises on failure."""
    ctx = _get_context()
    results: dict[str, dict[str, Any]] = {}

    # Read values
    pvs = ctx.get_pvs(*pv_names, timeout=timeout)
    for name, pv in zip(pv_names, pvs):
        try:
            reading = pv.read(timeout=timeout)
            val = float(reading.data[0]) if reading.data is not None else None
            results[name] = {
                "value": val,
                "units": getattr(reading.metadata, "units", b"").decode("utf-8", errors="replace")
                if hasattr(reading.metadata, "units") else "",
                "ts": str(reading.metadata.timestamp) if hasattr(reading.metadata, "timestamp") else "",
                "source": "live",
            }
        except Exception as exc:
            logger.warning("Failed to read PV %s: %s", name, exc)
            results[name] = {"value": None, "source": "error", "error": str(exc)}

    # Read drive limits (.DRVL / .DRVH) where available
    limit_pvs_low = [f"{n}.DRVL" for n in pv_names]
    limit_pvs_high = [f"{n}.DRVH" for n in pv_names]

    try:
        low_pvs = ctx.get_pvs(*limit_pvs_low, timeout=timeout)
        high_pvs = ctx.get_pvs(*limit_pvs_high, timeout=timeout)
        for name, lpv, hpv in zip(pv_names, low_pvs, high_pvs):
            if name not in results or results[name]["source"] == "error":
                continue
            try:
                drvl_reading = lpv.read(timeout=timeout)
                drvh_reading = hpv.read(timeout=timeout)
                results[name]["drvl"] = float(drvl_reading.data[0])
                results[name]["drvh"] = float(drvh_reading.data[0])
            except Exception:
                results[name]["drvl"] = None
                results[name]["drvh"] = None
    except Exception:
        for name in pv_names:
            if name in results:
                results[name].setdefault("drvl", None)
                results[name].setdefault("drvh", None)

    return results


def _mock_read(
    pv_names: list[str],
    soft_bounds: dict[str, list[float]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return plausible mock values. Uses env soft bounds if supplied."""
    results: dict[str, dict[str, Any]] = {}
    for name in pv_names:
        bounds = (soft_bounds or {}).get(name)
        if bounds and len(bounds) == 2:
            lo, hi = bounds
            val = lo + random.random() * (hi - lo)
            drvl = lo - 0.1 * abs(hi - lo)
            drvh = hi + 0.1 * abs(hi - lo)
        else:
            val = random.uniform(-10.0, 10.0)
            drvl = val - 5.0
            drvh = val + 5.0
        results[name] = {
            "value": round(val, 6),
            "drvl": round(drvl, 6),
            "drvh": round(drvh, 6),
            "units": "",
            "ts": "",
            "source": "mock",
        }
    return results


def read_live_machine(
    pv_names: list[str],
    soft_bounds: dict[str, list[float]] | None = None,
    timeout: float = 5.0,
) -> dict[str, dict[str, Any]]:
    """
    Read current PV values + drive limits. Falls back to mock on any failure.

    Returns:
        { "<pv>": { value, drvl, drvh, units, ts, source: "live"|"mock"|"error" } }
    """
    try:
        results = _try_caproto_read(pv_names, timeout=timeout)
    except Exception as exc:
        logger.info("Live read failed (%s), falling back to mock", exc)
        return _mock_read(pv_names, soft_bounds)

    # For any PV that errored individually, fall back to mock
    mock_needed = [n for n, r in results.items() if r.get("source") == "error"]
    if mock_needed:
        mock_vals = _mock_read(mock_needed, soft_bounds)
        for n in mock_needed:
            results[n] = mock_vals[n]

    return results

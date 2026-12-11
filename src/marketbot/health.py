"""Liveness marker for container health checks.

The bot has no HTTP port, so "healthy" means: the polling loop finished a cycle
recently. The loop touches a file after every cycle and the Docker HEALTHCHECK
runs `python -m marketbot healthcheck`, which compares the file's age with a
few poll intervals.
"""

from __future__ import annotations

import time
from pathlib import Path


def heartbeat_path(db_path: Path) -> Path:
    return db_path.parent / "last_cycle"


def touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def is_healthy(path: Path, max_age_seconds: float, now: float | None = None) -> bool:
    try:
        age = (time.time() if now is None else now) - path.stat().st_mtime
    except FileNotFoundError:
        return False
    return age <= max_age_seconds

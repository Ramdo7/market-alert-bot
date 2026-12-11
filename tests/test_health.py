from __future__ import annotations

import os
import time

from marketbot import health


def test_healthcheck_tracks_last_cycle(tmp_path):
    beat = health.heartbeat_path(tmp_path / "marketbot.db")
    assert not health.is_healthy(beat, max_age_seconds=900)  # loop never ran
    health.touch(beat)
    assert health.is_healthy(beat, max_age_seconds=900)
    stale = time.time() - 3600
    os.utime(beat, (stale, stale))
    assert not health.is_healthy(beat, max_age_seconds=900)

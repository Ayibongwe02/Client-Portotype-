"""Single-writer lock so heavy worker jobs never overlap (HEAVY_JOB_CONCURRENCY=1).

The always-on alert loop does not take this lock.
"""
from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LOCK_PATH = ROOT / "data" / "store" / "heavy.lock"


def _max_age() -> float:
    try:
        return float(os.environ.get("HEAVY_LOCK_MAX_AGE_SEC", "7200"))
    except ValueError:
        return 7200.0


def _concurrency() -> int:
    try:
        return max(1, int(os.environ.get("HEAVY_JOB_CONCURRENCY", "1")))
    except ValueError:
        return 1


def active_job() -> str | None:
    """Return the current heavy-job name, ignoring expired or unreadable locks."""
    try:
        if time.time() - LOCK_PATH.stat().st_mtime >= _max_age():
            return None
        return LOCK_PATH.read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return None


@contextmanager
def heavy_job(name: str):
    """Acquire the heavy-job lock or raise RuntimeError if another job holds it."""
    if _concurrency() > 1:
        yield
        return
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    if LOCK_PATH.exists():
        age = time.time() - LOCK_PATH.stat().st_mtime
        if age < _max_age():
            holder = LOCK_PATH.read_text(encoding="utf-8").strip() or "unknown"
            raise RuntimeError(f"heavy job '{holder}' is running ({age:.0f}s); refusing '{name}'")
    LOCK_PATH.write_text(name, encoding="utf-8")
    try:
        yield
    finally:
        try:
            if LOCK_PATH.exists() and LOCK_PATH.read_text(encoding="utf-8").strip() == name:
                LOCK_PATH.unlink()
        except Exception:
            pass

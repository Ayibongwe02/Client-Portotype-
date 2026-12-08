"""
Ma-yi Sentinel worker process (ROLE=worker).

Runs background loops without serving HTTP:
  - auto-scan
  - auto-retrain
  - live monitor (slow)
  - fast alert state machine
  - tape watcher is NOT run here (api tails the files)

Usage:
  ROLE=worker python -m worker.main
  or: bash start-worker.sh
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "delivery"))
sys.path.insert(0, str(ROOT / "data"))
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "api"))

# Import loops from api.main (they are pure asyncio, no FastAPI dependency inside)
# To avoid pulling the whole app, we re-implement thin wrappers or import carefully.


async def _run_worker() -> None:
    from engine.alert_state import touch_heartbeat, load_states
    from worker.alert_loop import alert_monitor_loop

    load_states()
    touch_heartbeat()

    # Import the existing loops. They live in api.main; importing the module
    # will create the FastAPI app object but we never serve it.
    import api.main as api_main

    tasks = [
        asyncio.create_task(alert_monitor_loop(broadcast=None), name="alert_monitor"),
    ]

    # Existing loops (logic unchanged)
    if os.environ.get("WORKER_HEAVY", "true").strip().lower() in ("1", "true", "yes", "on"):
        tasks.append(asyncio.create_task(api_main._auto_scan_loop(), name="auto_scan"))
        tasks.append(asyncio.create_task(api_main._auto_retrain_loop(), name="auto_retrain"))
        tasks.append(asyncio.create_task(api_main._live_monitor_loop(), name="live_monitor"))

    print(f"[worker] started {len(tasks)} loops (ROLE=worker)", flush=True)
    await asyncio.gather(*tasks)


def main() -> None:
    role = os.environ.get("ROLE", "all").strip().lower()
    if role not in ("worker", "all"):
        print(f"[worker] ROLE={role} — exiting (this process is for worker/all)", flush=True)
        sys.exit(0)
    try:
        asyncio.run(_run_worker())
    except KeyboardInterrupt:
        print("[worker] stopped", flush=True)


if __name__ == "__main__":
    main()

from datetime import datetime, timezone


def test_next_scan_lands_just_after_bar_close():
    import importlib, sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for sub in ("", "delivery", "data", "execution", "engine"):
        sys.path.insert(0, str(root / sub) if sub else str(root))
    main = importlib.import_module("api.main")
    now = datetime(2026, 12, 4, 10, 20, 0, tzinfo=timezone.utc)
    assert main._seconds_until_next_bar("1h", now, 75) == 40 * 60 + 75
    now = datetime(2026, 12, 4, 10, 0, 30, tzinfo=timezone.utc)  # inside offset window
    assert main._seconds_until_next_bar("1h", now, 75) == 45

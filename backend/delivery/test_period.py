import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
for sub in ("", "data", "engine", "delivery"):
    sys.path.insert(0, str(ROOT / sub) if sub else str(ROOT))

from delivery.runner import effective_period


def test_indices_get_enough_history():
    assert effective_period("^DJI", "1h", "5d") == "30d"
    assert effective_period("^STOXX50E", "1h", "10d") == "30d"


def test_fx_and_long_requests_unchanged():
    assert effective_period("EURUSD=X", "1h", "5d") == "5d"
    assert effective_period("^DJI", "1h", "60d") == "60d"

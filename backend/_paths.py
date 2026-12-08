"""Make the flat-module imports (``from candles import ...``) work no matter
how the app is launched.

start-react.sh exports PYTHONPATH with these directories, but running
``uvicorn api.main:app`` or ``python -m pytest`` directly (typical on Windows
or in an IDE) does not, and the app then dies with ModuleNotFoundError before
it ever starts. Importing this module is idempotent and side-effect free apart
from extending sys.path.
"""
import os
import sys

_ROOT = os.path.dirname(os.path.abspath(__file__))
for _sub in ("", "data", "delivery", "engine", "execution"):
    _p = os.path.join(_ROOT, _sub) if _sub else _ROOT
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.append(_p)

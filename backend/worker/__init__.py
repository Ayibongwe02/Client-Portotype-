# Worker package for Ma-yi Sentinel (ROLE=worker)
try:
    import _paths  # noqa: F401  (adds data/, delivery/, engine/ to sys.path)
except ImportError:
    import os as _os, sys as _sys
    _r = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    if _r not in _sys.path:
        _sys.path.insert(0, _r)
    import _paths  # noqa: F401

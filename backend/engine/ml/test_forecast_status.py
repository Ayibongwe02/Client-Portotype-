"""Forecaster status / retry / self-test, and the forecast-overwrite fix."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import engine.ml.forecast as F


def _reset(monkeypatch, tmp_path, enabled=True, pk=None):
    monkeypatch.setattr(F, "CACHE_DB", tmp_path / "fc.sqlite")
    monkeypatch.setattr(F, "_PIPE", None)
    monkeypatch.setattr(F, "_PIPE_ERROR", None)
    monkeypatch.setattr(F, "_PIPE_ERROR_AT", 0.0)
    monkeypatch.setenv("FORECAST_ENABLED", "true" if enabled else "false")
    monkeypatch.setattr(F, "_packages", lambda: pk if pk is not None else {"torch": True, "chronos": True})


def test_disabled(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path, enabled=False)
    st = F.status()
    assert st["state"] == "disabled" and st["available"] is False


def test_missing_packages_says_how_to_fix(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path, pk={"torch": False, "chronos": False})
    st = F.status()
    assert st["state"] == "missing_packages"
    assert "WITH_FORECAST=true" in st["message"]


def test_idle_until_something_has_run(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    st = F.status()
    assert st["state"] == "idle" and st["available"] is False and st["cached_forecasts"] == 0


def test_ready_when_another_process_has_produced_forecasts(monkeypatch, tmp_path):
    """The scan runs in another process, so the API must trust the shared cache."""
    _reset(monkeypatch, tmp_path)
    F.cache_put("k1", {"fc_available": 1})
    st = F.status()
    assert st["state"] == "ready" and st["available"] is True
    assert st["cached_forecasts"] == 1 and st["last_run"]


def test_load_failure_is_reported_then_retried_after_cooldown(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path)
    monkeypatch.setenv("FORECAST_RETRY_SEC", "600")
    calls = {"n": 0}

    class Boom:
        @staticmethod
        def from_pretrained(*a, **k):
            calls["n"] += 1
            raise OSError("no network")

    import types
    fake_torch = types.SimpleNamespace(set_num_threads=lambda n: None, float32=0)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "chronos", types.SimpleNamespace(BaseChronosPipeline=Boom))

    assert F._load_pipe() is None and calls["n"] == 1
    assert F.status()["state"] == "load_failed" and "no network" in F.status()["message"]
    assert F._load_pipe() is None and calls["n"] == 1          # inside cooldown: no hammering
    monkeypatch.setattr(F, "_PIPE_ERROR_AT", time.time() - 601)
    assert F._load_pipe() is None and calls["n"] == 2          # cooldown over: tries again


def test_self_test_reports_failing_stage(monkeypatch, tmp_path):
    _reset(monkeypatch, tmp_path, enabled=False)
    assert F.self_test()["stage"] == "enabled"
    _reset(monkeypatch, tmp_path, pk={"torch": True, "chronos": False})
    r = F.self_test()
    assert r["stage"] == "packages" and not r["ok"]
    _reset(monkeypatch, tmp_path)
    monkeypatch.setattr(F, "_load_pipe", lambda force=False: None)
    monkeypatch.setattr(F, "_PIPE_ERROR", "OSError: huggingface unreachable")
    r = F.self_test()
    assert r["stage"] == "model_load" and "huggingface" in r["message"]


def test_self_test_success_does_not_touch_cache(monkeypatch, tmp_path):
    import numpy as np
    _reset(monkeypatch, tmp_path)

    class Pipe:
        def predict_quantiles(self, context, prediction_length, quantile_levels):
            base = float(context[-1])
            q = np.stack([np.full(prediction_length, base + d) for d in (-0.001, 0.0005, 0.002)], axis=1)
            return q[None, :, :], None

    import types
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(
        tensor=lambda x, dtype=None: np.asarray(x), float32=0, set_num_threads=lambda n: None))
    monkeypatch.setattr(F, "_PIPE", Pipe())
    r = F.self_test()
    assert r["ok"] and r["sample"]["fc_band_atr"] > 0
    assert F.cache_summary()["count"] == 0


def test_replay_rescan_does_not_erase_stored_forecast(monkeypatch, tmp_path):
    import delivery.logger as L
    monkeypatch.setattr(L, "_PRIMARY", tmp_path)
    monkeypatch.setattr(L, "_FALLBACK", tmp_path)
    kw = dict(pair="EURUSD=X", timeframe="1h", bar_time="2026-12-04T10:00:00+00:00", pattern="engulfing",
              direction=1, final_score=80, fired=True, raw_score=70, entry=1.1, sl=1.09, tp=1.12,
              risk=0.01, rr=2.0, trend=1, sr_score=0.5, volatility="normal", outcome="pending",
              supersede_pair=False)
    sid = L.log_signal(**kw, meta={"forecast": {"fc_available": 1, "fc_p_up": 0.6}})
    L.log_signal(**kw, meta={"forecast": None, "live": False})
    row = next(r for r in L.get_signals(fired_only=False, limit=50) if r["id"] == sid)
    assert row["meta"]["forecast"] is not None, "re-scan erased the stored forecast"
    assert row["meta"]["forecast"]["fc_p_up"] == 0.6
    assert row["meta"]["live"] is False        # other keys still update normally

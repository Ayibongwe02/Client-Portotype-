"""
Tests for engine/ml/learner.py — Stage 3 feature expansion + walk-forward
validation. Uses isolated temp paths for MODEL_PATH/META_PATH so this never
touches the real model.joblib / meta.json the running desk relies on.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "delivery"))

from engine.ml import learner as ml  # noqa: E402


def _isolate(tmpdir: Path):
    ml.MODEL_PATH = tmpdir / "model.joblib"
    ml.META_PATH = tmpdir / "meta.json"


def _signal(pattern="tweezer_bottom", score=72.0, outcome="win", bar_time="2026-09-01T10:00:00+00:00",
            regime="with_long_trend", sentiment=None, pair="EURUSD=X"):
    return {
        "pair": pair, "final_score": score, "raw_score": score, "direction": 1 if score >= 0 else -1,
        "trend": 1, "sr_score": 0.7, "volatility": "normal", "rr": 1.5, "bar_time": bar_time,
        "pattern": pattern, "outcome": outcome, "fired": True,
        "sentiment_score": sentiment, "meta": {"regime": regime},
    }


def test_feature_vector_length_matches_feature_keys():
    vec = ml._feature_vector(_signal())
    assert len(vec) == len(ml.FEATURE_KEYS)


def test_feature_vector_defaults_are_neutral_when_fields_missing():
    vec = ml._feature_vector({"final_score": 40.0})
    # sentiment_score index and all regime one-hots should be 0 when absent
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    assert vec[idx["sentiment_score"]] == 0.0
    assert vec[idx["regime_with_trend"]] == 0.0
    assert vec[idx["regime_counter_early"]] == 0.0
    assert vec[idx["regime_counter_ignored"]] == 0.0
    assert vec[idx["regime_no_trend"]] == 0.0


def test_feature_vector_regime_one_hot_and_sentiment_scaling():
    vec = ml._feature_vector(_signal(regime="counter_trend_early", sentiment=50.0))
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    assert vec[idx["regime_counter_early"]] == 1.0
    assert vec[idx["regime_with_trend"]] == 0.0
    assert vec[idx["sentiment_score"]] == 0.5  # scaled /100


def test_live_evaluation_rows_excludes_bootstrap_replay_legacy_and_pending():
    rows = [
        _signal(outcome="win", bar_time="2026-09-01T10:00:00+00:00"),
        {**_signal(outcome="loss"), "meta": {"source": "replay"}},
        {**_signal(outcome="win"), "meta": {"source": "bootstrap"}},
        {**_signal(outcome="pending"), "meta": {"source": "live"}},
        {**_signal(outcome="loss"), "meta": {"source": "live"}},
    ]
    selected = ml._live_evaluation_rows(rows)
    assert len(selected) == 1
    assert selected[0]["outcome"] == "loss"
    assert (selected[0].get("meta") or {}).get("source") == "live"


def test_walk_forward_unavailable_below_min_samples():
    X = np.zeros((5, 3))
    y = np.array([1, 0, 1, 0, 1])
    result = ml._walk_forward(X, y)
    assert result["available"] is False
    assert "Need" in result["reason"]


def test_walk_forward_runs_on_separable_synthetic_data():
    # Build a chronological, perfectly separable toy dataset so walk-forward
    # has real signal to find (score >= 0.5 -> win) — sanity-checks the
    # plumbing (TimeSeriesSplit + GBClassifier + metrics), not model skill.
    rng = np.random.default_rng(7)
    n = 40
    scores = rng.uniform(0, 1, size=n)
    X = scores.reshape(-1, 1)
    y = (scores >= 0.5).astype(int)
    result = ml._walk_forward(X, y, n_splits=4)
    assert result["available"] is True
    assert result["n_tested"] > 0
    assert 0.0 <= result["accuracy"] <= 1.0
    assert result["auc"] is None or 0.0 <= result["auc"] <= 1.0


def test_stale_model_schema_is_discarded_on_load():
    tmpdir = Path(tempfile.mkdtemp())
    try:
        _isolate(tmpdir)
        import json
        ml.META_PATH.write_text(json.dumps({"feature_version": ml.FEATURE_VERSION - 1}))
        ml.MODEL_PATH.write_text("not actually a model")  # would crash joblib.load if loaded
        fresh = ml.MLLearner()
        assert fresh.model is None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_pool_count_cache_reuses_counts_then_invalidates_on_file_change(monkeypatch, tmp_path):
    imported_path = tmp_path / "imported.jsonl"
    bootstrap_path = tmp_path / "bootstrap.jsonl"
    imported_path.write_text(json.dumps(_signal(outcome="win")) + "\n", encoding="utf-8")
    bootstrap_path.write_text("", encoding="utf-8")
    monkeypatch.setattr(ml, "IMPORTED_LABELS_PATH", imported_path)
    monkeypatch.setattr(ml, "_pool_count_file_signature", lambda: (("fixture", imported_path.stat().st_size),))
    monkeypatch.setattr(
        ml,
        "_load_jsonl_rows",
        lambda path: [
            json.loads(line)
            for line in Path(path).read_text().splitlines()
            if line
        ] if Path(path).exists() else [],
    )
    monkeypatch.setattr("delivery.logger._load_all", lambda: [])
    with ml._pool_count_cache_lock:
        ml._pool_count_cache.update({"key": None, "at": 0.0, "counts": None})

    first = ml._label_pool_counts()
    imported_path.write_text(
        json.dumps(_signal(outcome="win", bar_time="2026-10-02T10:00:00+00:00")) + "\n" +
        json.dumps(_signal(outcome="loss", bar_time="2026-10-03T10:00:00+00:00")) + "\n",
        encoding="utf-8",
    )
    second = ml._label_pool_counts()

    assert first["n_imported"] == 1
    assert second["n_imported"] == 2


def test_pool_count_signature_ignores_live_signal_log_changes(monkeypatch, tmp_path):
    import delivery.logger as logger_mod

    live_log = tmp_path / "signals.jsonl"
    monkeypatch.setattr(logger_mod, "get_log_path", lambda: live_log)
    before = ml._pool_count_file_signature()
    live_log.write_text(json.dumps(_signal()) + "\n", encoding="utf-8")

    assert ml._pool_count_file_signature() == before


def test_pool_count_cache_serializes_concurrent_status_requests(monkeypatch):
    monkeypatch.setattr(ml, "_pool_count_file_signature", lambda: ("fixed",))
    with ml._pool_count_cache_lock:
        ml._pool_count_cache.update({"key": None, "at": 0.0, "counts": None})

    started = threading.Event()
    release = threading.Event()
    calls = 0
    counts = {"n_samples": 3}

    def calculate(live_rows=None):
        nonlocal calls
        calls += 1
        started.set()
        assert release.wait(timeout=2)
        return counts

    monkeypatch.setattr(ml, "_calculate_label_pool_counts", calculate)
    results = []
    first = threading.Thread(target=lambda: results.append(ml._label_pool_counts()))
    second = threading.Thread(target=lambda: results.append(ml._label_pool_counts()))
    first.start()
    assert started.wait(timeout=1)
    second.start()
    release.set()
    first.join(timeout=2)
    second.join(timeout=2)

    assert not first.is_alive()
    assert not second.is_alive()
    assert calls == 1
    assert results == [counts, counts]


def test_status_reuses_one_pool_count_for_health_and_summary(monkeypatch, tmp_path):
    _isolate(tmp_path)
    counts = {
        "n_live": 3,
        "n_imported": 5,
        "n_factory": 2,
        "n_bootstrap": 7,
        "n_samples": 17,
        "n_imported_total": 5,
        "n_factory_total": 2,
        "n_bootstrap_total": 7,
    }
    count_calls = 0

    def pool_counts(live_rows=None):
        nonlocal count_calls
        count_calls += 1
        return dict(counts)

    monkeypatch.setattr(ml, "_label_pool_counts", pool_counts)
    fresh = ml.MLLearner()
    count_calls = 0
    evaluated_counts = []
    monkeypatch.setattr(fresh, "_evaluate_health", lambda labeled=None: evaluated_counts.append(labeled))

    status = fresh.status()

    assert count_calls == 1
    assert evaluated_counts == [17]
    assert status["n_live"] == 3
    assert status["n_imported"] == 5
    assert status["n_factory"] == 2
    assert status["n_bootstrap"] == 7
    assert status["auto_retrain"]["labeled_closed"] == 17


def test_fit_status_is_active_only_during_fit(monkeypatch, tmp_path):
    _isolate(tmp_path)
    learner = ml.MLLearner()
    observed = []

    def fake_fit(min_samples):
        observed.append(learner.status()["training"])
        return {"ok": True}

    monkeypatch.setattr(learner, "_fit_from_logs", fake_fit)

    assert learner.fit_from_logs() == {"ok": True}
    assert observed == [True]
    assert learner.status()["training"] is False


def test_fit_from_logs_reports_walk_forward_and_regime_hit_rates(monkeypatch):
    tmpdir = Path(tempfile.mkdtemp())
    try:
        _isolate(tmpdir)
        rows = []
        regimes = ["with_long_trend", "counter_trend_early", "no_long_trend"]
        for i in range(20):
            outcome = "win" if i % 3 != 0 else "loss"
            row = _signal(
                score=60 + i, outcome=outcome, regime=regimes[i % 3],
                bar_time=f"2026-08-{(i % 28) + 1:02d}T10:00:00+00:00",
            )
            # Only explicit live labels join the live pool; replay labels are not live.
            row["meta"]["source"] = "live"
            rows.append(row)

        import delivery.logger as logger_mod  # noqa: E402
        monkeypatch.setattr(logger_mod, "get_signals", lambda **kwargs: rows)
        monkeypatch.setattr(ml, "IMPORTED_LABELS_PATH", tmpdir / "imported_labels.jsonl")
        monkeypatch.setattr(ml, "FACTORY_LABELS_PATH", tmpdir / "factory_labels.jsonl")
        monkeypatch.setattr(ml, "_load_jsonl_rows", lambda path: [])
        # Isolate from durable imported/bootstrap pools so this test asserts on the
        # 20 live rows it actually supplied. Without this, fit_from_logs mixes in up
        # to the configured bootstrap floor rows and inflate n_samples.
        monkeypatch.setenv("ML_BOOTSTRAP_FLOOR", "0")
        monkeypatch.setenv("ML_BOOTSTRAP_MAX_RATIO", "0")

        fresh = ml.MLLearner()
        result = fresh.fit_from_logs(min_samples=10)
        assert result["ok"] is True
        assert result["n_samples"] == 20
        assert result["n_live"] == 20
        assert result["n_imported"] == 0
        assert result["n_bootstrap"] == 0
        assert result["n_samples"] == 20
        assert result["live_only_walk_forward"]["n_live"] == 20
        assert result["live_only_walk_forward"]["available"] in (True, False)
        assert "walk_forward" in result
        assert set(result["regime_hit_rates"].keys()) == set(regimes)
        assert fresh.model is not None
        # reload from disk and confirm it round-trips (feature_version matches)
        reloaded = ml.MLLearner()
        assert reloaded.model is not None
        assert reloaded.walk_forward.get("available") in (True, False)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_fit_from_logs_keeps_imported_and_bootstrap_pools_separate(monkeypatch, tmp_path):
    _isolate(tmp_path)
    imported_path = tmp_path / "imported_labels.jsonl"
    bootstrap_path = ml.ROOT / "engine" / "ml" / "bootstrap_labels.jsonl"
    factory_path = tmp_path / "factory_labels.jsonl"
    monkeypatch.setattr(ml, "IMPORTED_LABELS_PATH", imported_path)
    monkeypatch.setattr(ml, "FACTORY_LABELS_PATH", factory_path)
    monkeypatch.setenv("ML_BOOTSTRAP_CAP", "2")
    monkeypatch.setenv("ML_BOOTSTRAP_FLOOR", "2")
    monkeypatch.setenv("ML_BOOTSTRAP_MAX_RATIO", "0")

    live_rows = [
        {**_signal(outcome="win", bar_time=f"2026-09-01T{i:02d}:00:00+00:00"), "meta": {"source": "live", "regime": "with_long_trend"}}
        for i in range(4)
    ]
    imported_rows = [
        {**_signal(outcome="loss" if i % 2 else "win", bar_time=f"2026-08-01T{i:02d}:00:00+00:00"), "meta": {"source": "imported", "regime": "no_long_trend"}}
        for i in range(5)
    ]
    bootstrap_rows = [
        {**_signal(outcome="win" if i % 2 else "loss", bar_time=f"2026-07-01T{i:02d}:00:00+00:00"), "meta": {"source": "bootstrap", "regime": "no_long_trend"}}
        for i in range(4)
    ]
    factory_rows = [
        {
            **_signal(
                outcome="win" if i % 2 else "loss",
                bar_time=f"2026-06-01T{i:02d}:00:00+00:00",
            ),
            "meta": {"seed": "label_factory", "regime": "with_long_trend"},
        }
        for i in range(3)
    ]
    monkeypatch.setattr(
        ml,
        "_load_jsonl_rows",
        lambda path: imported_rows if Path(path) == imported_path
        else (
            bootstrap_rows if Path(path) == bootstrap_path
            else (factory_rows if Path(path) == factory_path else [])
        ),
    )
    monkeypatch.setattr("delivery.logger.get_signals", lambda **kwargs: live_rows)
    result = ml.MLLearner().fit_from_logs(min_samples=5)
    assert result["n_live"] == 4
    assert result["n_imported"] == 5
    assert result["n_factory"] == 3
    assert result["n_bootstrap"] == 2
    assert result["n_samples"] == 14


def test_imported_pool_counts_are_not_limited_to_25000(monkeypatch, tmp_path):
    imported_path = tmp_path / "imported.jsonl"
    factory_path = tmp_path / "factory.jsonl"
    imported_rows = [
        {**_signal(outcome="win" if i % 2 else "loss", bar_time=f"2026-01-{(i % 28) + 1:02d}T{i:05d}:00+00:00"), "id": i + 1}
        for i in range(25_001)
    ]
    monkeypatch.setattr(ml, "IMPORTED_LABELS_PATH", imported_path)
    monkeypatch.setattr(ml, "FACTORY_LABELS_PATH", factory_path)
    monkeypatch.setattr(ml, "_load_jsonl_rows", lambda path: imported_rows if Path(path) == imported_path else [])
    monkeypatch.setattr("delivery.logger.get_signals", lambda **kwargs: [])
    with ml._pool_count_cache_lock:
        ml._pool_count_cache.update({"key": None, "at": 0.0, "counts": None})

    counts = ml._label_pool_counts(live_rows=[])

    assert counts["n_imported"] == 25_001
    assert counts["n_samples"] == (
        counts["n_live"] + counts["n_imported"] + counts["n_factory"] + counts["n_bootstrap"]
    )
    assert not hasattr(ml, "MAX_IMPORTED_LABELS")


def test_fit_pool_counts_separate_imported_from_bootstrap(monkeypatch, tmp_path):
    _isolate(tmp_path)
    imported_path = tmp_path / "imported.jsonl"
    bootstrap_path = ml.ROOT / "engine" / "ml" / "bootstrap_labels.jsonl"
    factory_path = tmp_path / "factory_labels.jsonl"
    monkeypatch.setattr(ml, "IMPORTED_LABELS_PATH", imported_path)
    monkeypatch.setattr(ml, "FACTORY_LABELS_PATH", factory_path)
    monkeypatch.setenv("ML_BOOTSTRAP_CAP", "2")
    monkeypatch.setenv("ML_BOOTSTRAP_FLOOR", "2")
    monkeypatch.setenv("ML_BOOTSTRAP_MAX_RATIO", "0")

    live_rows = [
        {**_signal(outcome="win", bar_time=f"2026-09-01T{i:02d}:00:00+00:00"), "meta": {"source": "live"}}
        for i in range(4)
    ]
    imported_rows = [
        {**_signal(outcome="win" if i % 2 else "loss", bar_time=f"2026-08-01T{i:02d}:00:00+00:00"), "meta": {"source": "imported"}}
        for i in range(5)
    ]
    bootstrap_rows = [
        {**_signal(outcome="win" if i % 2 else "loss", bar_time=f"2026-07-01T{i:02d}:00:00+00:00"), "meta": {"source": "bootstrap"}}
        for i in range(4)
    ]
    monkeypatch.setattr("delivery.logger.get_signals", lambda **kwargs: live_rows)
    monkeypatch.setattr(
        ml,
        "_load_jsonl_rows",
        lambda path: imported_rows if Path(path) == imported_path
        else (bootstrap_rows if Path(path) == bootstrap_path else []),
    )

    result = ml.MLLearner().fit_from_logs(min_samples=5)

    assert result["n_live"] == 4
    assert result["n_imported"] == 5
    assert result["n_factory"] == 0
    assert result["n_bootstrap"] == 2
    assert result["n_samples"] == 11


def test_auto_retrain_does_not_count_imported_growth_as_new_live_labels(monkeypatch, tmp_path):
    _isolate(tmp_path)
    learner = ml.MLLearner()
    learner.model = object()
    learner.n_train = 10
    learner.n_live = 2
    learner.n_imported = 8
    learner.n_bootstrap = 0
    learner._n_at_last_fit = 10
    learner._live_at_last_fit = 2
    learner._last_auto_fit_ts = None

    monkeypatch.setattr(ml, "_label_pool_counts", lambda: {
        "n_live": 2, "n_imported": 500, "n_factory": 0, "n_bootstrap": 0, "n_samples": 502,
    })
    monkeypatch.setattr(ml, "_min_new_labels", lambda: 2)
    monkeypatch.setattr(ml, "_min_samples", lambda: 1)
    monkeypatch.setattr(learner, "fit_from_logs", lambda **kwargs: {"ok": True, "n_samples": 502})

    result = learner.maybe_retrain(reason="import_labels")

    assert result["skipped"] is True
    assert result["new_labels"] == 0
    assert result["n_live"] == 2
    assert result["n_imported"] == 500


def test_model_discarded_when_sklearn_version_differs():
    """A pickle from another sklearn build must not be loaded silently."""
    tmpdir = Path(tempfile.mkdtemp())
    try:
        _isolate(tmpdir)
        learner = ml.MLLearner()
        learner.model = object()
        learner.n_train = 12
        learner._save()
        assert ml.MODEL_PATH.exists()

        # Same version -> loads
        assert ml.MLLearner().model is not None

        # Different version -> discarded, with a reason the API can surface
        real = ml._SKLEARN_VERSION
        try:
            ml._SKLEARN_VERSION = "0.0.0-not-a-real-version"
            fresh = ml.MLLearner()
            assert fresh.model is None
            assert "discarded" in (fresh.model_discard_reason or "")
        finally:
            ml._SKLEARN_VERSION = real
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_learning_paused_is_never_restored_from_meta():
    """The removed auto-block must not come back via a stale meta.json."""
    tmpdir = Path(tempfile.mkdtemp())
    try:
        _isolate(tmpdir)
        ml.META_PATH.write_text(json.dumps({
            "feature_version": ml.FEATURE_VERSION,
            "sklearn_version": ml._SKLEARN_VERSION,
            "learning_paused": True,
            "n_train": 5,
        }))
        assert ml.MLLearner().learning_paused is False
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    import inspect

    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    passed = 0
    for t in tests:
        sig = inspect.signature(t)
        if "monkeypatch" in sig.parameters:
            # tiny stand-in so this file runs without pytest installed
            class _MonkeyPatch:
                def __init__(self):
                    self._undo = []

                def setattr(self, obj, name, value):
                    self._undo.append((obj, name, getattr(obj, name)))
                    setattr(obj, name, value)

                def setenv(self, name, value):
                    existed = name in os.environ
                    old = os.environ.get(name)
                    self._undo.append((os, name, (existed, old)))
                    os.environ[name] = value

                def undo(self):
                    for obj, name, old in reversed(self._undo):
                        if obj is os:
                            existed, value = old
                            if existed:
                                os.environ[name] = value
                            else:
                                os.environ.pop(name, None)
                        else:
                            setattr(obj, name, old)

            mp = _MonkeyPatch()
            try:
                t(mp)
            finally:
                mp.undo()
        else:
            t()
        passed += 1
        print(f"  ok: {t.__name__}")
    print(f"\n{passed}/{len(tests)} ML learner tests passed.")


def test_pattern_map_covers_every_engine_pattern():
    from patterns import PATTERN_COLUMNS
    for name in PATTERN_COLUMNS:
        assert ml.PATTERN_MAP.get(name, 0) != 0, f"{name} would encode as 0"


def test_pattern_features_are_one_hot_not_ordinal():
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    hammer = ml._feature_vector(_signal(pattern="hammer"))
    tweezer = ml._feature_vector(_signal(pattern="tweezer"))
    assert hammer[idx["pattern_hammer"]] == 1.0
    assert hammer[idx["pattern_tweezer"]] == 0.0
    assert tweezer[idx["pattern_tweezer"]] == 1.0
    assert tweezer[idx["pattern_hammer"]] == 0.0


def test_shape_and_pattern_context_interactions_are_encoded():
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    signal = {
        **_signal(pattern="doji"),
        "meta": {
            "zone": "demand_fresh",
            "pattern_hits": ["doji", "tweezer"],
            "candle_shape": {
                "body_to_range": 0.05,
                "upper_wick_to_range": 0.45,
                "lower_wick_to_range": 0.50,
                "close_position": 0.55,
                "range_to_avg": 1.2,
            },
        },
    }
    vec = ml._feature_vector(signal)
    assert vec[idx["candle_body_to_range"]] == 0.05
    assert vec[idx["candle_range_to_avg"]] == 1.2
    assert vec[idx["pattern_pair_doji_tweezer"]] == 1.0
    assert vec[idx["doji_fresh_zone"]] == 1.0


def test_feature_vector_uses_neutral_defaults_for_new_features():
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    vec = ml._feature_vector({"final_score": 40.0})
    assert vec[idx["pattern_pair_doji_tweezer"]] == 0.0
    assert vec[idx["candle_body_to_range"]] == 0.0
    assert vec[idx["doji_fresh_zone"]] == 0.0


def test_tweezer_pattern_alias_maps_to_engine_category():
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    row = ml._normalize_external_label({"pattern": "tweezer_bottom", "outcome": "win"})
    assert row["pattern"] == "tweezer"
    assert ml._feature_vector(row)[idx["pattern_tweezer"]] == 1.0


def test_candle_geometry_uses_only_current_and_prior_closed_bars():
    import pandas as pd
    from patterns import candle_shape_features

    candles = pd.DataFrame(
        [
            {"Open": 1.0, "High": 2.0, "Low": 1.0, "Close": 1.5},
            {"Open": 10.0, "High": 14.0, "Low": 8.0, "Close": 12.0},
            {"Open": 12.0, "High": 100.0, "Low": 11.0, "Close": 99.0},
        ]
    )
    shape = candle_shape_features(candles, 1)
    assert shape["body_to_range"] == round(2 / 6, 6)
    assert shape["upper_wick_to_range"] == round(2 / 6, 6)
    assert shape["lower_wick_to_range"] == round(2 / 6, 6)
    assert shape["range_to_avg"] == 5.0


def test_structure_and_zone_features_follow_direction():
    idx = {k: i for i, k in enumerate(ml.FEATURE_KEYS)}
    long_sig = {**_signal(score=70.0), "meta": {"regime": "with_long_trend", "structure": "bullish_bos", "zone": "demand_fresh"}}
    v = ml._feature_vector(long_sig)
    assert v[idx["structure_with"]] == 1.0 and v[idx["zone_with"]] == 1.0 and v[idx["zone_fresh"]] == 1.0
    short_sig = {**_signal(score=-70.0), "meta": {"regime": "with_long_trend", "structure": "bullish_bos", "zone": "opposing_zone"}}
    v = ml._feature_vector(short_sig)
    assert v[idx["structure_against"]] == 1.0 and v[idx["zone_opposing"]] == 1.0

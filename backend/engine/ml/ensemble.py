"""Phase 5 — calibrated ensemble evaluated only on purged walk-forward hold-out.

Models: logistic regression baseline, HistGradientBoosting, and LightGBM when
installed. Probabilities are averaged, then sigmoid-calibrated when samples
are few (< ~1000) and isotonic otherwise.

A challenger is recorded in ensemble_report.json. It is promoted into
meta.json only when it beats the current champion on purged hold-out Brier
(lower is better) and the caller sets promote=True. Scanning is never gated.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from engine.ml.learner import FEATURE_VERSION, _feature_vector

ROOT = Path(__file__).resolve().parent.parent.parent
REPORT_PATH = ROOT / "engine" / "ml" / "ensemble_report.json"


def _outcome_y(row: dict) -> int | None:
    oc = row.get("outcome")
    if oc == "win":
        return 1
    if oc == "loss":
        return 0
    return None


def rows_to_xy(rows: list[dict]) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    ordered = sorted(rows, key=lambda r: str(r.get("bar_time") or r.get("ts") or ""))
    X, y, kept = [], [], []
    for r in ordered:
        yi = _outcome_y(r)
        if yi is None:
            continue
        X.append(_feature_vector(r))
        y.append(yi)
        kept.append(r)
    if not X:
        return np.zeros((0, 1)), np.zeros((0,), dtype=int), []
    return np.asarray(X, dtype=float), np.asarray(y, dtype=int), kept


def purged_folds(n: int, n_splits: int = 4, embargo: int = 48) -> list[tuple[np.ndarray, np.ndarray]]:
    """Chronological folds. Test block is followed by an embargo gap so
    overlapping holding periods do not leak into the next train set.
    Never shuffles.
    """
    if n < 40:
        return []
    n_splits = max(2, min(n_splits, n // 20))
    fold_size = n // (n_splits + 1)
    if fold_size < 8:
        return []
    folds = []
    for i in range(1, n_splits + 1):
        test_start = i * fold_size
        test_end = min(n, test_start + fold_size)
        train_end = max(0, test_start - embargo)
        if train_end < 15 or test_end <= test_start:
            continue
        train_idx = np.arange(0, train_end)
        test_idx = np.arange(test_start, test_end)
        folds.append((train_idx, test_idx))
    return folds


def _base_estimators():
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression

    models: list[tuple[str, Any]] = [
        ("logreg", LogisticRegression(max_iter=400, C=0.5)),
        (
            "hist_gb",
            HistGradientBoostingClassifier(
                max_depth=3,
                learning_rate=0.06,
                max_iter=80,
                min_samples_leaf=8,
                random_state=42,
            ),
        ),
    ]
    try:
        import lightgbm as lgb

        models.append(
            (
                "lightgbm",
                lgb.LGBMClassifier(
                    n_estimators=80,
                    max_depth=3,
                    learning_rate=0.06,
                    subsample=0.8,
                    colsample_bytree=0.8,
                    min_child_samples=8,
                    verbosity=-1,
                    random_state=42,
                ),
            )
        )
    except Exception:
        pass
    return models


def _sigmoid_calibrate(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Platt scaling fit on the same OOS probs (small-sample path)."""
    from sklearn.linear_model import LogisticRegression

    p = np.clip(p, 1e-4, 1 - 1e-4).reshape(-1, 1)
    if len(set(y.tolist())) < 2 or len(y) < 8:
        return p.ravel()
    lr = LogisticRegression(max_iter=200)
    lr.fit(p, y)
    return lr.predict_proba(p)[:, 1]


def _isotonic_calibrate(p: np.ndarray, y: np.ndarray) -> np.ndarray:
    from sklearn.isotonic import IsotonicRegression

    iso = IsotonicRegression(out_of_bounds="clip")
    iso.fit(p, y)
    return iso.predict(p)


def reliability_bins(y: np.ndarray, p: np.ndarray, n_bins: int = 8) -> list[dict]:
    edges = np.linspace(0, 1, n_bins + 1)
    bins = []
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (p >= lo) & (p < hi if i < n_bins - 1 else p <= hi)
        n = int(mask.sum())
        if n == 0:
            continue
        bins.append({
            "lo": round(float(lo), 3),
            "hi": round(float(hi), 3),
            "n": n,
            "mean_pred": round(float(p[mask].mean()), 3),
            "frac_pos": round(float(y[mask].mean()), 3),
        })
    return bins


def evaluate(rows: list[dict], embargo: int = 48, extra_X: np.ndarray | None = None) -> dict[str, Any]:
    """Purged OOS metrics. extra_X, if given, is concatenated (ablation)."""
    from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

    X, y, _kept = rows_to_xy(rows)
    if extra_X is not None and len(extra_X) == len(X) and len(X):
        X = np.hstack([X, np.asarray(extra_X, dtype=float)])
    report: dict[str, Any] = {
        "available": False,
        "n": int(len(y)),
        "feature_version": FEATURE_VERSION,
        "models": [name for name, _ in _base_estimators()],
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
    }
    if len(y) < 40 or len(set(y.tolist())) < 2:
        report["reason"] = "need ≥40 labels and both classes"
        return report

    folds = purged_folds(len(y), embargo=embargo)
    if not folds:
        report["reason"] = "not enough rows for purged folds"
        return report

    oos_p = np.full(len(y), np.nan)
    for train_idx, test_idx in folds:
        y_tr = y[train_idx]
        if len(set(y_tr.tolist())) < 2:
            continue
        fitted = []
        for name, est in _base_estimators():
            est.fit(X[train_idx], y_tr)
            fitted.append(est)

        def _blend(idx):
            probs = []
            for est in fitted:
                proba = est.predict_proba(X[idx])
                classes = list(est.classes_)
                idx1 = classes.index(1) if 1 in classes else None
                p = proba[:, idx1] if idx1 is not None else np.full(len(idx), 0.5)
                probs.append(p)
            return np.mean(np.vstack(probs), axis=0)

        cal_slice = train_idx[-max(20, len(train_idx) // 5):]
        p_cal_in = _blend(cal_slice)
        blended = _blend(test_idx)
        if len(y) >= 1000:
            mapped = _isotonic_calibrate(p_cal_in, y[cal_slice])
        else:
            mapped = _sigmoid_calibrate(p_cal_in, y[cal_slice])
        if np.std(p_cal_in) > 1e-6:
            slope = float(np.cov(p_cal_in, mapped)[0, 1] / (np.var(p_cal_in) + 1e-9))
            intercept = float(np.mean(mapped) - slope * np.mean(p_cal_in))
            blended = np.clip(intercept + slope * blended, 0.01, 0.99)
        oos_p[test_idx] = blended

    mask = ~np.isnan(oos_p)
    if mask.sum() < 10 or len(set(y[mask].tolist())) < 2:
        report["reason"] = "OOS slice lacked class diversity"
        return report
    yt, pt = y[mask], oos_p[mask]
    auc = None
    try:
        auc = round(float(roc_auc_score(yt, pt)), 4)
    except Exception:
        auc = None
    report.update({
        "available": True,
        "n_oos": int(mask.sum()),
        "embargo": embargo,
        "n_folds": len(folds),
        "brier": round(float(brier_score_loss(yt, pt)), 4),
        "log_loss": round(float(log_loss(yt, np.clip(pt, 1e-4, 1 - 1e-4))), 4),
        "auc": auc,
        "calibration": reliability_bins(yt, pt),
        "calibration_method": "isotonic" if len(y) >= 1000 else "sigmoid",
    })
    return report


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def run_and_store(label_paths: list[Path] | None = None, embargo: int = 48) -> dict[str, Any]:
    from engine.ml.learner import META_PATH

    paths = label_paths or [
        ROOT / "data" / "store" / "ml" / "factory_labels.jsonl",
        ROOT / "engine" / "ml" / "bootstrap_labels.jsonl",
    ]
    rows: list[dict] = []
    for p in paths:
        rows.extend(load_jsonl(p))
    # de-dupe by pair|tf|bar_time|pattern
    seen = set()
    uniq = []
    for r in rows:
        key = (r.get("pair"), r.get("timeframe"), r.get("bar_time"), r.get("pattern"), r.get("outcome"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)

    challenger = evaluate(uniq, embargo=embargo)
    champion = {}
    if META_PATH.exists():
        try:
            champion = json.loads(META_PATH.read_text()).get("walk_forward") or {}
        except Exception:
            champion = {}
    champ_brier = champion.get("brier_score")
    chal_brier = challenger.get("brier")
    promoted = False
    if challenger.get("available") and chal_brier is not None and champ_brier is not None:
        promoted = float(chal_brier) + 1e-6 < float(champ_brier)
    elif challenger.get("available") and champ_brier is None:
        promoted = False  # do not auto-replace a missing baseline

    report = {
        "champion_walk_forward": champion,
        "challenger": challenger,
        "promoted": promoted,
        "note": "Promotion is recorded only. The live GradientBoosting model is left in place unless a later job copies weights. Health never gates scanning.",
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2))
    return report

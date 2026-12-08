import edge_gate as g


def _row(pattern, outcome, regime="with_long_trend", pair="EURUSD=X", bar="2026-01-01T00:00:00", rr=1.5, source="replay"):
    return {"fired": True, "outcome": outcome, "pattern": pattern, "pair": pair, "timeframe": "1h",
            "bar_time": bar, "direction": 1, "rr": rr, "meta": {"regime": regime, "source": source}}


def _many(pattern, wins, losses, **kw):
    rows = []
    for i in range(wins + losses):
        rows.append(_row(pattern, "win" if i < wins else "loss", bar=f"2026-01-01T{i:04d}", **kw))
    return rows


def test_duplicates_count_once():
    rows = [_row("hammer", "win"), _row("hammer", "win")]
    assert g.build_table(rows)["overall"]["n"] == 1


def test_bootstrap_and_unresolved_excluded():
    rows = [_row("hammer", "win", source="bootstrap"), _row("hammer", "pending"), {**_row("hammer", "win"), "fired": False}]
    assert g.build_table(rows)["overall"]["n"] == 0


def test_losing_bucket_is_gated_and_winning_allowed():
    rows = _many("doji", 5, 45) + _many("engulfing", 30, 20)
    t = g.build_table(rows)
    assert g.decide(t, "doji", "with_long_trend", "EURUSD=X")["allow"] is False
    assert g.decide(t, "engulfing", "with_long_trend", "EURUSD=X")["allow"] is True


def test_insufficient_history_fails_open():
    t = g.build_table(_many("hammer", 2, 3))
    d = g.decide(t, "hammer", "with_long_trend", "EURUSD=X")
    assert d["allow"] is True and d["reason"] == "insufficient_history"


def test_small_bucket_is_shrunk_toward_parent():
    rows = _many("tweezer", 10, 90) + _many("tweezer", 3, 0, regime="no_long_trend")
    t = g.build_table(rows)
    b = t["buckets"]["PR:tweezer|no_long_trend"]
    assert b["win_rate"] == 1.0 and b["shrunk_win_rate"] < 0.5


def test_breakeven_matches_rr():
    assert abs(g.expectancy_r(0.4, 1.5)) < 1e-9

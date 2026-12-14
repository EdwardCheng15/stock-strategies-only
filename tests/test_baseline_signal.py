"""月線基準影子訊號：「今天剛站上上揚月線就買」，用同樣出場規則追蹤，跟系統 BUY 比較。"""
import numpy as np
import pandas as pd

from stock_strategies import performance as perf
from stock_strategies.indicators import ma_trend_entry


def _closes(vals):
    return pd.Series(np.array(vals, dtype=float))


# ---------- 觸發條件 ----------
def test_triggers_on_first_day_above_rising_ma20():
    # 一路緩漲（月線上揚），最後兩天先跌破、再站回
    up = list(np.linspace(100, 130, 30))
    closes = up + [up[-1] * 0.85, up[-1] * 1.02]
    assert ma_trend_entry(_closes(closes)) is True


def test_no_trigger_when_already_above_yesterday():
    closes = list(np.linspace(100, 130, 30))  # 每天都在月線上 → 不是「剛站上」
    assert ma_trend_entry(_closes(closes)) is False


def test_no_trigger_when_ma20_falling():
    down = list(np.linspace(130, 100, 30))
    closes = down + [down[-1] * 0.97, down[-1] * 1.20]  # 站上月線，但月線往下
    assert ma_trend_entry(_closes(closes)) is False


def test_no_trigger_with_short_history():
    assert ma_trend_entry(_closes([100, 101, 102])) is False


# ---------- 寫入 Performance ----------
def _sig(sid, trigger, action="WATCH", **kw):
    return {"action": action, "date": "2026-12-10", "stock_id": sid, "name": sid,
            "entry_price": 100, "stop_loss_pct": 8.0,
            "trend": {"ma20_entry": trigger}, **kw}


def test_baseline_recorded_alongside_buy_and_blocked():
    signals = [
        _sig("2317", True, action="BUY", signal_score=70),
        _sig("2330", True),
        _sig("2454", False),
        _sig("2603", True, blocked_by="5日漲幅過大"),
    ]
    recs = perf.update_performance([], signals)
    kinds = sorted((r["stock_id"], r["kind"]) for r in recs if r["kind"] != "WATCH")
    assert kinds == [("2317", "BASELINE"), ("2317", "BUY"),
                     ("2330", "BASELINE"),
                     ("2603", "BASELINE"), ("2603", "BLOCKED")]


def test_baseline_not_reopened_while_tracking():
    existing = [{"signal_date": "2026-12-01", "stock_id": "2330", "kind": "BASELINE",
                 "status": perf.TRACKING}]
    recs = perf.update_performance(existing, [_sig("2330", True)])
    assert sum(1 for r in recs if r["stock_id"] == "2330" and r["kind"] == "BASELINE") == 1


def test_baseline_reopens_after_previous_exit():
    existing = [{"signal_date": "2026-11-01", "stock_id": "2330", "kind": "BASELINE",
                 "status": perf.DONE, "ret_net": 3.0, "t20_ret": 2.0}]
    recs = perf.update_performance(existing, [_sig("2330", True)])
    assert sum(1 for r in recs if r["stock_id"] == "2330" and r["kind"] == "BASELINE") == 2


# ---------- 統計 ----------
def test_summary_reports_baseline_separately():
    recs = [
        {"kind": "BUY", "status": perf.DONE, "ret_net": 5.0, "hold_days": 10, "exit_reason": "破均線停利"},
        {"kind": "BASELINE", "status": perf.DONE, "ret_net": 2.0, "alpha_exit": 1.0},
        {"kind": "BASELINE", "status": perf.DONE, "ret_net": -1.0, "alpha_exit": -3.0},
        {"kind": "BASELINE", "status": perf.TRACKING},
    ]
    s = perf.summary(recs)
    assert s["count"] == 1  # BUY 統計不受基準影響
    assert s["baseline"] == {"count": 2, "avg_ret": 0.5, "winrate": 50.0,
                             "avg_alpha": -1.0, "tracking": 1}


def test_old_kinds_unchanged():
    assert perf.kind_of({}) == "BUY"
    assert perf.kind_of({"kind": "blocked"}) == "BLOCKED"
    assert perf.kind_of({"kind": "BASELINE"}) == "BASELINE"

"""跳空放棄的訊號：不實際進場，但用開盤價假設進場、照同樣規則追蹤，檢驗 +3.5% 放棄線該不該調。"""
import numpy as np
import pandas as pd

from stock_strategies import performance as perf


def _frame(opens, closes):
    d = pd.bdate_range("2026-01-05", periods=len(closes))
    o, c = np.array(opens, float), np.array(closes, float)
    return pd.DataFrame({"date": d, "open": o, "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c})


def _run(px, records):
    bench = _frame([50] * len(px), [50] * len(px))
    orig = perf.get_price_history
    perf.get_price_history = lambda sid, years=1: bench.copy() if sid == "0050" else px.copy()
    try:
        return perf.update_performance(records, [])
    finally:
        perf.get_price_history = orig


def _rec(px):
    return {"signal_date": px["date"].iloc[0].strftime("%Y-%m-%d"), "stock_id": "3443",
            "kind": "BUY", "entry_close": 100, "stop_pct": 0.08, "status": perf.TRACKING}


def test_gap_skipped_signal_tracked_hypothetically():
    # 昨收 100，開盤 110（跳空 +10%）→ 放棄；之後跌破停損（110×0.92=101.2）
    opens = [100, 110, 104, 99] + [99] * 25
    closes = [100, 105, 100, 99] + [99] * 25
    r = _run(_frame(opens, closes), [_rec(_frame(opens, closes))])[0]
    assert r["status"] == perf.SKIPPED            # 仍標記為放棄，不算進實際績效
    assert r["entry_open"] == 110
    assert r["exit_reason"] == "停損出場"
    assert r["ret_net"] < 0                       # 假設追進會虧 → 放棄是對的
    assert r["t20_ret"] is not None


def test_gap_skipped_record_stops_updating_once_complete():
    opens = [100, 110, 104, 99] + [99] * 25
    closes = [100, 105, 100, 99] + [99] * 25
    px = _frame(opens, closes)
    r = _run(px, [_rec(px)])[0]
    frozen = dict(r)
    again = _run(px, [r])[0]
    assert again == frozen


def test_normal_entry_unchanged():
    opens = [100, 101] + [101 + i for i in range(1, 28)]
    closes = [100, 101] + [101 + i for i in range(1, 28)]
    px = _frame(opens, closes)
    r = _run(px, [_rec(px)])[0]
    assert r["status"] == perf.TRACKING           # 沒跳空 → 照常追蹤
    assert r["entry_open"] == 101


def test_summary_reports_gap_skipped_separately():
    recs = [
        {"kind": "BUY", "status": perf.DONE, "ret_net": 4.0, "hold_days": 10, "exit_reason": "破均線停利"},
        {"kind": "BUY", "status": perf.SKIPPED, "ret_net": -6.0},
        {"kind": "BUY", "status": perf.SKIPPED, "ret_net": 2.0},
        {"kind": "BUY", "status": perf.SKIPPED},  # 舊紀錄或還沒出場
        {"kind": "BASELINE", "status": perf.SKIPPED, "ret_net": 9.0},  # 不混進 BUY 的跳空統計
    ]
    s = perf.summary(recs)
    assert s["count"] == 1 and s["skipped"] == 3
    assert s["gap_skipped"] == {"count": 2, "avg_ret": -2.0, "winrate": 50.0}

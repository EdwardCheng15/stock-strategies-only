"""WATCH 前 6 名影子追蹤：用和 BUY 相同規則，檢驗 BUY 的篩選條件有沒有用。"""
from stock_strategies import performance as perf


def _w(sid, score, **kw):
    return {"action": "WATCH", "date": "2026-12-10", "stock_id": sid, "name": sid,
            "entry_price": 100, "stop_loss_pct": 8.0, "signal_score": score, **kw}


def test_top6_watch_recorded_blocked_excluded():
    signals = [_w(f"{1000 + i}", 60 + i) for i in range(8)]
    signals.append(_w("2603", 99, blocked_by="5日漲幅過大"))  # 已有 BLOCKED 紀錄，不算 WATCH
    signals.append({"action": "BUY", "date": "2026-12-10", "stock_id": "2330", "signal_score": 80,
                    "entry_price": 100, "stop_loss_pct": 8.0})
    recs = perf.update_performance([], signals)
    watch = sorted(r["stock_id"] for r in recs if r["kind"] == "WATCH")
    assert watch == [f"{1000 + i}" for i in range(2, 8)]  # 分數最高的 6 檔
    assert {r["kind"] for r in recs if r["stock_id"] == "2603"} == {"BLOCKED"}


def test_watch_not_reopened_while_tracking():
    existing = [{"signal_date": "2026-12-09", "stock_id": "1001", "kind": "WATCH", "status": perf.TRACKING}]
    recs = perf.update_performance(existing, [_w("1001", 70)])
    assert sum(1 for r in recs if r["stock_id"] == "1001") == 1


def test_kind_of_watch():
    assert perf.kind_of({"kind": "WATCH"}) == "WATCH"


def test_summary_reports_watch_separately():
    recs = [
        {"kind": "BUY", "status": perf.DONE, "ret_net": 5.0, "hold_days": 10, "exit_reason": "破均線停利"},
        {"kind": "WATCH", "status": perf.DONE, "ret_net": 3.0, "alpha_exit": 1.0},
        {"kind": "WATCH", "status": perf.DONE, "ret_net": -1.0, "alpha_exit": -1.0},
        {"kind": "WATCH", "status": perf.TRACKING},
    ]
    s = perf.summary(recs)
    assert s["count"] == 1
    assert s["watch"] == {"count": 2, "avg_ret": 1.0, "winrate": 50.0, "avg_alpha": 0.0, "tracking": 1}

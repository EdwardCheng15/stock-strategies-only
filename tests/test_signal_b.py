import numpy as np
import pandas as pd

from stock_strategies import performance as perf
from stock_strategies.indicators import add_indicators
from stock_strategies.signal_b import revenue_accelerating, squeeze_breakout


def _rev(yoys):
    periods = pd.date_range("2026-01-01", periods=len(yoys), freq="MS")
    return pd.DataFrame({"period": periods,
                         "avail_date": periods + pd.offsets.MonthEnd(0) + pd.Timedelta(days=10),
                         "yoy": yoys})


def test_revenue_accelerating_uses_only_published_months():
    rev = _rev([0.05, 0.10, 0.20, 0.30, -0.5])  # 第 5 個月（5 月營收）6/10 才公布
    ok, y = revenue_accelerating(rev, as_of="2026-06-05")
    assert ok and y == [0.10, 0.20, 0.30]
    ok, _ = revenue_accelerating(rev, as_of="2026-06-15")  # 公布後變成衰退
    assert not ok


def test_revenue_not_accelerating():
    assert not revenue_accelerating(_rev([0.30, 0.20, 0.25, 0.40]), as_of="2026-12-31")[0]
    assert not revenue_accelerating(_rev([0.01, 0.05, 0.08, 0.12]), as_of="2026-12-31")[0]  # 最新 <15%


def _px(closes, vols):
    d = pd.bdate_range("2026-01-01", periods=len(closes))
    c = np.array(closes, float)
    return add_indicators(pd.DataFrame({"date": d, "open": c, "high": c * 1.005, "low": c * 0.995,
                                        "close": c, "volume": np.array(vols, float)}))


def test_squeeze_breakout_detected():
    rng = np.random.default_rng(1)
    noisy = list(100 + rng.normal(0, 3, 120))      # 波動大
    calm = list(100 + rng.normal(0, 0.3, 39))      # 壓縮
    closes = noisy + calm + [calm[-1] * 1.06]      # 帶量長紅突破
    vols = [1000] * 159 + [3000]
    assert squeeze_breakout(_px(closes, vols))
    vols_low = [1000] * 160                        # 沒有量
    assert not squeeze_breakout(_px(closes, vols_low))


def test_signal_b_recorded_in_performance_and_summary(monkeypatch):
    monkeypatch.setattr(perf, "get_price_history", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no network")))
    signals = [{"action": "WATCH", "date": "2026-12-04", "stock_id": "2344", "name": "華邦電",
                "entry_price": 50, "stop_loss_pct": 8.0, "signal_score": 60,
                "signal_b": {"label": "x", "yoy": [20, 30, 40]},
                "components": {"tech_signals": ["均線多頭"]}}]
    recs = perf.update_performance([], signals)
    assert recs[0]["kind"] == perf.SIGNAL_B and recs[0]["rules"] == "營收加速突破、均線多頭"
    recs[0].update({"status": perf.DONE, "ret_net": 10.0, "alpha_exit": 4.0})
    s = perf.summary(recs)
    assert s["count"] == 0 and s["signal_b"]["count"] == 1 and s["signal_b"]["avg_alpha"] == 4.0

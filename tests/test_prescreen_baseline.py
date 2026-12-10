"""技術分初篩淘汰的全市場候選，也要算月線基準，否則基準只涵蓋技術分高的股票、比較不公平。"""
import numpy as np
import pandas as pd

import main
from stock_strategies import data, indicators


def _px(closes):
    d = pd.bdate_range("2026-01-05", periods=len(closes))
    c = np.array(closes, float)
    return pd.DataFrame({"date": d, "open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1000})


def test_prescreen_skipped_stock_still_feeds_baseline(monkeypatch):
    up = list(np.linspace(100, 130, 120))
    crossing = up + [up[-1] * 0.85, up[-1] * 1.02]   # 今天剛站上上揚月線
    flat = [100.0] * 122                             # 沒觸發
    prices = {"1111": _px(crossing), "2222": _px(flat)}
    monkeypatch.setattr(data, "get_price_history", lambda sid, years=3: prices[sid].copy())
    monkeypatch.setattr(indicators, "tech_score_at", lambda row, params=None: {"score": 0})

    pool = [{"stock_id": "1111", "name": "甲"}, {"stock_id": "2222", "name": "乙"}]
    kept, skipped, extra = main._prescreen_by_tech(pool, min_tech=50)

    assert kept == [] and skipped == 2
    assert [s["stock_id"] for s in extra] == ["1111"]
    s = extra[0]
    assert s["trend"]["ma20_entry"] is True
    assert s["action"] == "SKIP"                     # 不會變成 BUY / BLOCKED
    assert s["entry_price"] == round(crossing[-1], 2)
    assert 0 < s["stop_loss_pct"] < 100

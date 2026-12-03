import pandas as pd

from stock_strategies.backtest import _market_ok_series
from stock_strategies.cache import _dedupe_rows


def test_same_date_different_values_keeps_latest():
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-12-02", "2026-12-03", "2026-12-03"]),
        "stock_id": ["TAIEX"] * 3,
        "close": [100.0, 101.0, 102.5],
    })
    out = _dedupe_rows(df)
    assert len(out) == 2
    assert out[out["date"] == "2026-12-03"]["close"].iloc[0] == 102.5


def test_long_format_rows_on_same_date_are_kept():
    df = pd.DataFrame({
        "date": pd.to_datetime(["2026-12-03"] * 3),
        "stock_id": ["2317"] * 3,
        "name": ["Foreign_Investor", "Investment_Trust", "Dealer_self"],
        "buy": [1, 2, 3],
    })
    assert len(_dedupe_rows(df)) == 3


def test_market_filter_tolerates_duplicate_index_dates():
    m = pd.DataFrame({
        "date": pd.to_datetime(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-03"]),
        "close": [1.0, 2.0, 3.0, 3.1],
    })
    df = pd.DataFrame({"date": pd.to_datetime(["2026-12-02", "2026-12-03"])})
    s = _market_ok_series(df, m, 2)
    assert len(s) == 2

"""候選日期過期判斷：週末才跑完的盤後（例如 GitHub 延遲到週六）代表的是週五的資料。"""
from datetime import date

from stock_strategies.premarket_confirm import staleness_note


def test_weekend_batch_counts_from_friday():
    # 週五盤後延遲到週六才跑完 → 週二早上已隔 2 個交易日（週五、週一）
    assert "已隔 2 個交易日" in staleness_note("2026-12-12", today=date(2026, 12, 15))


def test_weekend_batch_fresh_on_monday():
    assert staleness_note("2026-12-12", today=date(2026, 12, 14)) == ""


def test_weekday_batch_unchanged():
    assert staleness_note("2026-12-14", today=date(2026, 12, 15)) == ""
    assert "已隔 2 個交易日" in staleness_note("2026-12-11", today=date(2026, 12, 15))

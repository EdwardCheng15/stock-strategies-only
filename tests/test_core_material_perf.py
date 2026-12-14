"""核心持股、重大訊息熔斷、成績單（被擋訊號／0050 超額報酬／盤前標記）"""
from datetime import date

import numpy as np
import pandas as pd

from stock_strategies import performance as perf
from stock_strategies.material_news import classify, parse_rows
from stock_strategies.portfolio_guard import allocate_buy_signals, is_core_holding, strategy_cost
from stock_strategies.premarket_confirm import confirm_candidates


# ---------- 核心持股 ----------
def test_core_holding_default_0050(monkeypatch):
    monkeypatch.delenv("CORE_HOLDINGS", raising=False)
    assert is_core_holding("0050") and is_core_holding("50")
    assert not is_core_holding("2330")


def test_core_holding_excluded_from_strategy_exposure(monkeypatch):
    monkeypatch.setenv("CORE_HOLDINGS", "0050")
    pos = [{"stock_id": "0050", "shares": 1000, "avg_cost": 76},
           {"stock_id": "2317", "shares": 60, "avg_cost": 230}]
    assert strategy_cost(pos) == 60 * 230
    buys = [{"stock_id": "2330", "position_size_pct": 10.0}]
    allocate_buy_signals(buys, pos, total_capital=148863, max_total_exposure_pct=70.0)
    assert buys[0]["allocated_size_pct"] == 10.0  # 0050 不再吃掉額度


def test_core_holding_can_be_disabled(monkeypatch):
    monkeypatch.setenv("CORE_HOLDINGS", "")
    assert not is_core_holding("0050")


# ---------- 重大訊息 ----------
def test_classify_levels():
    assert classify("本公司董事會決議辦理現金增資發行新股") == "block"
    assert classify("公告本公司辦理現金減資") == "warn"
    assert classify("取消辦理現金增資案") is None
    assert classify("公告本公司董事會通過113年度財務報告") is None


def test_parse_rows_lookback_and_field_names():
    rows = [
        {"發言日期": "1151204", "公司代號": "2317", "主旨": "公告本公司發生停工"},
        {"發言日期": "1151101", "公司代號": "2330", "主旨": "違約"},  # 太舊
        {"SpokesmanDate": "20261205", "CompanyCode": "6770", "Subject": "更換會計師"},
    ]
    out = parse_rows(rows, today=date(2026, 12, 7))
    assert out["2317"]["level"] == "block"
    assert out["6770"]["level"] == "warn"
    assert "2330" not in out


def test_confirm_candidates_material_block_and_warn():
    batch = [
        {"stock_id": "2317", "name": "鴻海", "action": "BUY", "entry_price": 200, "signal_score": 70},
        {"stock_id": "2330", "name": "台積電", "action": "BUY", "entry_price": 1000, "signal_score": 72},
        {"stock_id": "2454", "name": "聯發科", "action": "BUY", "entry_price": 1200, "signal_score": 68},
    ]
    material = {"by_stock": {"2317": {"level": "block", "subjects": ["辦理現金增資"]},
                             "2330": {"level": "warn", "subjects": ["更換會計師"]}},
                "ok": False, "note": "⚠️ 上櫃重大訊息抓取失敗"}
    c = confirm_candidates(batch, None, {"level": "normal"}, material=material)
    assert [s["stock_id"] for s in c["downgraded"]] == ["2317"]
    buys = {s["stock_id"]: s for s in c["buys"]}
    assert any("重大訊息" in n for n in buys["2330"]["confirm_notes"])
    assert buys["2454"]["confirm_notes"] == []
    assert "⚠️ 上櫃重大訊息抓取失敗" in c["header_notes"]


# ---------- 成績單 ----------
def _px(start, closes):
    d = pd.bdate_range(start, periods=len(closes))
    c = np.array(closes, dtype=float)
    return pd.DataFrame({"date": d, "open": c, "high": c, "low": c, "close": c})


def test_blocked_signals_tracked_separately_with_alpha(monkeypatch):
    stock = _px("2026-01-05", [100] + [100 + i for i in range(1, 30)])
    bench = _px("2026-01-05", [50] * 30)
    monkeypatch.setattr(perf, "get_price_history",
                        lambda sid, years=1: bench.copy() if sid == "0050" else stock.copy())
    day0 = stock["date"].iloc[0].strftime("%Y-%m-%d")
    signals = [
        {"action": "BUY", "date": day0, "stock_id": "2317", "name": "鴻海", "entry_price": 100,
         "stop_loss_pct": 8.0, "signal_score": 70, "allocated_size_pct": 0,
         "components": {"tech_score": 65, "backtest_winrate": 0.6, "tech_signals": ["均線多頭", "KD黃金交叉"]}},
        {"action": "WATCH", "blocked_by": "5日漲幅過大", "date": day0, "stock_id": "2330", "name": "台積電",
         "entry_price": 100, "stop_loss_pct": 8.0, "signal_score": 66},
        {"action": "WATCH", "date": day0, "stock_id": "2454", "name": "聯發科", "entry_price": 100},
    ]
    recs = perf.update_performance([], signals)
    assert {r["stock_id"]: r["kind"] for r in recs if r["kind"] != "WATCH"} == {"2317": "BUY", "2330": "BLOCKED"}
    assert {r["stock_id"] for r in recs if r["kind"] == "WATCH"} == {"2454"}  # 未被擋下的 WATCH 進影子追蹤
    buy = next(r for r in recs if r["stock_id"] == "2317")
    assert buy["block_reason"].startswith("水位已滿")
    assert buy["rules"] == "均線多頭、KD黃金交叉" and buy["bt_winrate"] == 0.6

    recs = perf.update_performance(recs, [])
    buy = next(r for r in recs if r["stock_id"] == "2317")
    assert buy["entry_date"] == stock["date"].iloc[1].strftime("%Y-%m-%d")
    # 0050 持平，所以超額報酬 = 個股報酬
    assert buy["alpha_t5"] == buy["t5_ret"]
    assert buy["alpha_t20"] == buy["t20_ret"]


def test_summary_excludes_blocked_and_reports_filters():
    recs = [
        {"kind": "BUY", "status": perf.DONE, "ret_net": 5.0, "hold_days": 10, "exit_reason": "破均線停利", "alpha_exit": 2.0},
        {"status": perf.DONE, "ret_net": -2.0, "hold_days": 5, "exit_reason": "停損出場"},  # 舊紀錄（無 kind）= BUY
        {"kind": "BLOCKED", "block_reason": "大盤破月線", "status": perf.DONE, "ret_net": -4.0},
        {"kind": "BLOCKED", "block_reason": "大盤破月線", "status": perf.DONE, "ret_net": 1.0},
    ]
    s = perf.summary(recs)
    assert s["count"] == 2 and s["avg_alpha"] == 2.0
    assert s["blocked"]["大盤破月線"] == {"count": 2, "avg_ret": -1.5, "winrate": 50.0}


def test_mark_premarket():
    recs = [{"signal_date": "2026-12-04", "stock_id": "2317", "kind": "BUY"},
            {"signal_date": "2026-12-04", "stock_id": "2330", "kind": "BUY"},
            {"signal_date": "2026-12-04", "stock_id": "2454", "kind": "BLOCKED"}]
    confirmed = {"buys": [{"stock_id": "2317", "confirm_notes": []}],
                 "downgraded": [{"stock_id": "2330", "confirm_notes": ["夜盤大跌 -2.0%"]},
                                {"stock_id": "2454", "confirm_notes": ["x"]}]}
    assert perf.mark_premarket(recs, "2026-12-04", confirmed) == 2
    assert recs[0]["premarket"] == "確認"
    assert recs[1]["premarket"].startswith("暫緩：夜盤大跌")
    assert "premarket" not in recs[2]


# ---------- 同產業上限 ----------
def test_industry_cap_limits_same_industry(monkeypatch):
    monkeypatch.setenv("CORE_HOLDINGS", "0050")
    ind = {"2408": "半導體業", "2344": "半導體業", "2337": "半導體業", "2317": "其他電子業", "0050": "ETF"}
    pos = [{"stock_id": "0050", "shares": 1000, "avg_cost": 76},
           {"stock_id": "2408", "shares": 100, "avg_cost": 300}]  # 30000 / 100000 = 30%
    buys = [{"stock_id": "2344", "position_size_pct": 8.0},
            {"stock_id": "2337", "position_size_pct": 8.0},
            {"stock_id": "2317", "position_size_pct": 8.0}]
    allocate_buy_signals(buys, pos, total_capital=100000, max_total_exposure_pct=70.0, max_archetype_exposure_pct=100.0,
                         industry_of=ind, max_industry_pct=40.0)
    a = {b["stock_id"]: b for b in buys}
    assert a["2344"]["allocated_size_pct"] == 8.0           # 30% + 8% = 38%
    assert a["2337"]["allocated_size_pct"] == 2.0           # 只剩 2%
    assert not a["2337"].get("industry_capped")
    assert a["2317"]["allocated_size_pct"] == 8.0           # 不同產業不受影響


def test_industry_cap_full_marks_capped(monkeypatch):
    monkeypatch.setenv("CORE_HOLDINGS", "0050")
    ind = {"2408": "半導體業", "2344": "半導體業"}
    pos = [{"stock_id": "2408", "shares": 100, "avg_cost": 400}]  # 40%
    buys = [{"stock_id": "2344", "position_size_pct": 8.0}]
    allocate_buy_signals(buys, pos, total_capital=100000, max_total_exposure_pct=70.0, max_archetype_exposure_pct=100.0,
                         industry_of=ind, max_industry_pct=40.0)
    assert buys[0]["allocated_size_pct"] == 0.0 and buys[0]["industry_capped"]


def test_industry_cap_skipped_without_map():
    buys = [{"stock_id": "2344", "position_size_pct": 8.0}]
    allocate_buy_signals(buys, [{"stock_id": "2408", "shares": 100, "avg_cost": 400}],
                         total_capital=100000, max_total_exposure_pct=70.0, max_archetype_exposure_pct=100.0, industry_of={})
    assert buys[0]["allocated_size_pct"] == 8.0

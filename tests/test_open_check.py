from stock_strategies import open_check as oc
from stock_strategies.realtime import Quote

DAY = "2026-12-09"


def q(sid, open_=None, last=None, prev=None, up=None, vol=None, ask=None, bid=None, date="20261210"):
    return Quote(sid, sid, date, open_, last, prev, up, None, vol, ask, bid)


def _perf():
    return [
        {"signal_date": DAY, "stock_id": "3163", "name": "波若威", "kind": "BUY", "premarket": "確認", "gap_cap": 433.15},
        {"signal_date": DAY, "stock_id": "8069", "name": "元太", "kind": "BUY", "premarket": "確認（夜盤偏多）", "gap_cap": 139.72},
        {"signal_date": DAY, "stock_id": "2317", "name": "鴻海", "kind": "BUY", "premarket": "暫緩：夜盤大跌", "gap_cap": 210.0},
        {"signal_date": DAY, "stock_id": "2330", "name": "台積電", "kind": "BLOCKED", "premarket": "", "gap_cap": 1100.0},
        {"signal_date": "2026-12-08", "stock_id": "3443", "name": "創意", "kind": "BUY", "premarket": "確認", "gap_cap": 6929.32},
    ]


def _signals():
    return [
        {"date": DAY, "stock_id": "3163", "name": "波若威", "action": "BUY", "stop_loss_price": 355.72, "signal_score": 69.4, "position_size_pct": 8.0, "entry_price": 418.5},
        {"date": DAY, "stock_id": "8069", "name": "元太", "action": "BUY", "stop_loss_price": 114.75, "signal_score": 65.1, "position_size_pct": 9.0, "entry_price": 135},
        {"date": DAY, "stock_id": "2317", "name": "鴻海", "action": "BUY", "stop_loss_price": 190.0, "signal_score": 66.0, "position_size_pct": 7.0, "entry_price": 200},
        {"date": DAY, "stock_id": "3711", "name": "日月光", "action": "WATCH", "signal_score": 74.3},
        {"date": DAY, "stock_id": "2330", "name": "台積電", "action": "WATCH", "signal_score": 71.9},
    ]


# ---------- 清單 ----------
def test_buy_list_uses_premarket_confirmed():
    buys, fallback = oc.buy_list(_perf(), _signals(), DAY)
    assert not fallback
    assert [b["stock_id"] for b in buys] == ["3163", "8069"]
    assert buys[0]["stop_price"] == 355.72 and buys[0]["gap_cap"] == 433.15


def test_buy_list_falls_back_to_signals():
    perf = [dict(r, premarket="") for r in _perf()]
    buys, fallback = oc.buy_list(perf, _signals(), DAY)
    assert fallback
    assert {b["stock_id"] for b in buys} == {"3163", "8069", "2317"}
    assert next(b for b in buys if b["stock_id"] == "2317")["gap_cap"] == 207.0  # 200 × 1.035


def test_watch_list_top_by_score():
    assert [w["stock_id"] for w in oc.watch_list(_signals(), DAY, n=1)] == ["3711"]


# ---------- 第 1~3 項 ----------
def test_judge_buy_gap_skip():
    assert oc.judge_buy(q("3163", open_=436.0, prev=418.5), 433.15, 355.72) == "跳空放棄"


def test_judge_buy_ok():
    assert oc.judge_buy(q("8069", open_=135.5, prev=135.0, ask=136.0), 139.72, 114.75) == "可進場"


def test_judge_buy_below_stop():
    assert oc.judge_buy(q("2317", open_=189.0, prev=200.0, ask=189.5), 207.0, 190.0) == "跌破停損"


def test_judge_buy_locked_limit_up():
    assert oc.judge_buy(q("1234", open_=110.0, prev=100.0, up=110.0, ask=None), 200.0, 90.0) == "無法成交"


def test_judge_buy_no_trade_yet():
    assert oc.judge_buy(q("1234", open_=None, prev=100.0), 103.5, 90.0) == "尚無成交價"
    assert oc.judge_buy(None, 103.5, 90.0) == "尚無成交價"


# ---------- 第 5 項 ----------
def test_holding_stop_breakeven():
    assert oc.holding_stop({"avg_cost": 100, "peak_price": 106, "stop_pct": 0.08}, 0.06) == 100
    assert oc.holding_stop({"avg_cost": 100, "peak_price": 103, "stop_pct": 0.08}, 0.06) == 92.0


def test_holding_alerts_excludes_core(monkeypatch):
    monkeypatch.setenv("CORE_HOLDINGS", "0050")
    pos = [{"stock_id": "0050", "name": "元大台灣50", "avg_cost": 100, "peak_price": 100, "stop_pct": 0.08},
           {"stock_id": "2454", "name": "聯發科", "avg_cost": 1000, "peak_price": 1000, "stop_pct": 0.08},
           {"stock_id": "2317", "name": "鴻海", "avg_cost": 200, "peak_price": 200, "stop_pct": 0.08}]
    quotes = {"0050": q("0050", open_=80.0), "2454": q("2454", open_=910.0), "2317": q("2317", open_=199.0)}
    alerts = oc.holding_alerts(pos, quotes, 0.06)
    assert [a["stock_id"] for a in alerts] == ["2454"]
    assert alerts[0]["stop"] == 920.0 and round(alerts[0]["pct_below"], 2) == 1.09


# ---------- 第 6、8 項 ----------
def test_night_mismatch():
    assert oc.night_mismatch(2.77, -0.3) == "開盤與夜盤方向相反"
    assert oc.night_mismatch(0.3, -0.3) is None
    assert oc.night_mismatch(None, -0.3) is None
    assert oc.night_mismatch(-1.2, 0.5) == "開盤與夜盤方向相反"


def test_vol_ratio():
    assert oc.vol_ratio(500, 2_000_000) == 0.25
    assert oc.vol_ratio(None, 2_000_000) is None
    assert oc.vol_ratio(500, 0) is None


# ---------- 第 7、9 項 ----------
def test_fades():
    rows = [{"stock_id": "3163", "name": "波若威"}, {"stock_id": "8069", "name": "元太"}, {"stock_id": "4979", "name": "華星光"}]
    quotes = {"3163": q("3163", open_=436.0, last=412.5, prev=418.5),
              "8069": q("8069", open_=135.0, last=139.0, prev=135.0),
              "4979": q("4979", open_=352.5, last=345.0, prev=338.5)}
    out = {f["stock_id"]: f for f in oc.fades(rows, quotes)}
    assert set(out) == {"3163", "4979"}
    assert out["3163"]["below_prev"] and not out["4979"]["below_prev"]


def test_watch_triggers():
    watch = [{"stock_id": "3711", "name": "日月光"}, {"stock_id": "2330", "name": "台積電"}]
    quotes = {"3711": q("3711", last=180.0, vol=6000), "2330": q("2330", last=1200.0, vol=1000)}
    hist = {"3711": {"high20": 175.0, "avg20": 10_000_000}, "2330": {"high20": 1150.0, "avg20": 30_000_000}}
    assert oc.watch_triggers(watch, quotes, hist) == ["3711"]  # 2330 量不足

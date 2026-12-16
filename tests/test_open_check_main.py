import importlib

import pytest

from stock_strategies.realtime import Quote

DAY = "2026-12-09"


def q(sid, open_, last, prev, date):
    return Quote(sid, sid, date, open_, last, prev, None, None, 1000, open_, open_)


@pytest.fixture
def app(monkeypatch):
    m = importlib.import_module("open_check")
    sent = []
    monkeypatch.setattr(m, "send_telegram", lambda text: sent.append(text) or True)
    monkeypatch.setattr(m, "today_str", lambda: "20261210")
    monkeypatch.setattr(m, "read_latest_signals", lambda limit=300: [
        {"date": DAY, "stock_id": "3163", "name": "波若威", "action": "BUY", "stop_loss_price": 355.72,
         "signal_score": 69.4, "position_pct": 8.0, "entry_price": 418.5},
        {"date": DAY, "stock_id": "3711", "name": "日月光", "action": "WATCH", "signal_score": 74.3}])
    monkeypatch.setattr(m, "read_performance", lambda: [
        {"signal_date": DAY, "stock_id": "3163", "kind": "BUY", "premarket": "確認", "gap_cap": 433.15}])
    writes = []
    monkeypatch.setattr(m, "write_performance", lambda recs: writes.append(recs))
    monkeypatch.setattr(m, "load_positions", lambda: [])
    monkeypatch.setattr(m, "get_night_session", lambda: {"pct": 2.77})
    monkeypatch.setattr(m, "allocate_note", lambda buys: "")
    monkeypatch.setattr(m, "price_stats", lambda ids: {})
    m._sent, m._writes = sent, writes
    return m


def _quotes(date="20261210", last_3163=436.0):
    return {"t00": q("t00", 36700.0, 36700.0, 36800.0, date),
            "3163": q("3163", 436.0, last_3163, 418.5, date),
            "3711": q("3711", 180.0, 181.0, 178.0, date)}


def test_holiday_skips(app, monkeypatch):
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: _quotes(date="20261209"))
    assert app.main(["--phase", "0905"]) == 0
    assert app._sent == [] and app._writes == []


def test_failure_sends_notice(app, monkeypatch):
    def boom(ids):
        raise RuntimeError("down")
    monkeypatch.setattr(app, "fetch_quotes", boom)
    assert app.main(["--phase", "0905"]) == 0
    assert len(app._sent) == 1 and "開盤資料取得失敗" in app._sent[0]


def test_0905_sends_and_marks(app, monkeypatch):
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: _quotes())
    assert app.main(["--phase", "0905"]) == 0
    assert "⛔ 3163" in app._sent[0] and "開盤與夜盤方向相反" in app._sent[0]
    assert app._writes[0][0]["open_check"] == "跳空放棄"


def test_dry_run_prints_not_sends(app, monkeypatch, capsys):
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: _quotes())
    assert app.main(["--phase", "0905", "--dry-run"]) == 0
    assert app._sent == [] and app._writes == []
    assert "3163" in capsys.readouterr().out


def test_0930_quiet_sends_nothing(app, monkeypatch):
    quiet = _quotes(last_3163=440.0)
    quiet["3711"] = q("3711", 180.0, 181.0, 178.0, "20261210")
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: quiet)
    assert app.main(["--phase", "0930"]) == 0
    assert app._sent == []
    assert app._writes and app._writes[0][0]["px_0930"] == 440.0


def test_t00_missing_is_failure_not_holiday(app, monkeypatch):
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: {})
    assert app.main(["--phase", "0905"]) == 0
    assert len(app._sent) == 1 and "開盤資料取得失敗" in app._sent[0]


def test_stale_batch_warns_and_does_not_write(app, monkeypatch):
    monkeypatch.setattr(app, "today_str", lambda: "20261217")
    quotes = _quotes(date="20261217")
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: quotes)
    assert app.main(["--phase", "0905"]) == 0
    assert "已隔" in app._sent[0] and app._writes == []


def test_quotes_cover_all_batch_rows(app, monkeypatch):
    seen = {}
    monkeypatch.setattr(app, "read_performance", lambda: [
        {"signal_date": DAY, "stock_id": "3163", "kind": "BUY", "premarket": "確認", "gap_cap": 433.15},
        {"signal_date": DAY, "stock_id": "2603", "kind": "BLOCKED"},
        {"signal_date": DAY, "stock_id": "1101", "kind": "BASELINE"}])
    def fq(ids):
        seen["ids"] = set(ids)
        return _quotes()
    monkeypatch.setattr(app, "fetch_quotes", fq)
    app.main(["--phase", "0905"])
    assert {"2603", "1101"} <= seen["ids"]


def test_industry_capped_buy_is_flagged(app, monkeypatch):
    monkeypatch.setattr(app, "fetch_quotes", lambda ids: dict(_quotes(), **{"3163": q("3163", 420.0, 420.0, 418.5, "20261210")}))
    def alloc(buys):
        for b in buys:
            b["industry_capped"] = True
            b["allocated_size_pct"] = 0.0
        return ""
    monkeypatch.setattr(app, "allocate_note", alloc)
    app.main(["--phase", "0905"])
    assert "同產業上限" in app._sent[0]


def test_failure_message_names_the_stage(app, monkeypatch, capsys):
    def boom(ids):
        raise TimeoutError("x")
    monkeypatch.setattr(app, "fetch_quotes", boom)
    assert app.main(["--phase", "0905"]) == 0
    assert "即時報價" in app._sent[0]
    assert "TimeoutError" in capsys.readouterr().err  # 完整 traceback 進 journal


def test_failure_message_names_sheets_stage(app, monkeypatch):
    def boom(limit=300):
        raise ConnectionError("x")
    monkeypatch.setattr(app, "read_latest_signals", boom)
    assert app.main(["--phase", "0905"]) == 0
    assert "Google Sheets" in app._sent[0]

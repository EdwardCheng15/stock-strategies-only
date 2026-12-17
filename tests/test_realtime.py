import json
from pathlib import Path

from stock_strategies import realtime

FIXTURE = Path(__file__).parent / "fixtures" / "mis_sample.json"


def _payload():
    return json.loads(FIXTURE.read_text())


def test_parse_fixture():
    q = realtime.parse_quotes(_payload())
    tsmc = q["2330"]
    assert tsmc.open == 2045.0 and tsmc.last == 2045.0  # z='-' 時用 trade.z（最後一筆成交）
    assert tsmc.price == 2045.0
    assert tsmc.prev_close == 2010.0 and tsmc.limit_up == 2210.0
    assert tsmc.volume_lots == 16410 and tsmc.date == "20261214"
    assert q["8069"].last == 137.5 and q["8069"].price == 137.5
    assert q["t00"].open == 37321.96 and q["t00"].prev_close == 36814.39


def test_dash_fields_are_none():
    p = {"msgArray": [{"c": "9999", "n": "x", "d": "20261214", "o": "-", "z": "-", "y": "10.0",
                       "u": "11.0", "w": "9.0", "v": "-", "a": "-", "b": "-"}]}
    q = realtime.parse_quotes(p)["9999"]
    assert q.open is None and q.last is None and q.volume_lots is None
    assert q.best_ask is None and q.best_bid is None and q.price is None


def test_fetch_batches_tse_and_otc():
    calls = []

    class R:
        def json(self):
            return {"msgArray": [{"c": "t00", "d": "20261216", "o": "1", "y": "1"}]}

        def raise_for_status(self):
            pass

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(params["ex_ch"])
        return R()

    ids = [f"{1000 + i}" for i in range(30)]
    realtime.fetch_quotes(ids, get=fake_get)
    chans = [c for call in calls for c in call.split("|")]
    assert len(calls) >= 2 and all(len(c.split("|")) <= 50 for c in calls)
    assert "tse_t00.tw" in chans and "tse_1000.tw" in chans and "otc_1000.tw" in chans


def test_first_level_skips_market_order_zero():
    p = {"msgArray": [{"c": "1111", "d": "20261214", "o": "100", "z": "-", "y": "99",
                       "a": "0.0000_101.0000_", "b": "0.0000_99.5000_"}]}
    q = realtime.parse_quotes(p)["1111"]
    assert q.best_ask == 101.0 and q.best_bid == 99.5


class _Resp:
    def json(self):
        return {"msgArray": [{"c": "t00", "d": "20261216", "o": "1", "y": "1"}]}

    def raise_for_status(self):
        pass


class _Empty(_Resp):
    def json(self):
        return {"msgArray": []}


class _Http503(_Resp):
    status_code = 503

    def raise_for_status(self):
        raise realtime.requests.exceptions.HTTPError("503", response=self)


def _timeout(*a, **k):
    raise realtime.requests.exceptions.ReadTimeout("slow")


def test_hedge_first_success_wins_within_round():
    n = []

    def get(url, params=None, headers=None, timeout=None):
        n.append(1)
        if len(n) <= 2:
            return _timeout()
        return _Resp()

    sleeps = []
    q = realtime.fetch_quotes(["2330"], get=get, sleep=sleeps.append)
    assert "t00" in q and sleeps == []  # 同一輪 3 個請求中有一個成功 → 不需要下一輪


def test_next_round_after_all_failed_and_logs_details(capsys):
    n = []

    def get(url, params=None, headers=None, timeout=None):
        n.append(1)
        if len(n) == 1:
            return _Http503()
        if len(n) <= 3:
            return _timeout()
        return _Resp()

    sleeps = []
    q = realtime.fetch_quotes(["2330"], get=get, sleep=sleeps.append)
    out = capsys.readouterr().out
    assert "t00" in q and len(sleeps) == 1
    assert "第 1 輪" in out and "HTTP 503" in out and "ReadTimeout" in out and "秒" in out


def test_empty_msgarray_counts_as_failure():
    n = []

    def get(url, params=None, headers=None, timeout=None):
        n.append(1)
        return _Empty() if len(n) <= 3 else _Resp()

    sleeps = []
    q = realtime.fetch_quotes(["2330"], get=get, sleep=sleeps.append)
    assert "t00" in q and len(sleeps) == 1


def test_raises_after_all_rounds():
    calls = []

    def dead(url, params=None, headers=None, timeout=None):
        calls.append(1)
        return _timeout()

    try:
        realtime.fetch_quotes(["2330"], get=dead, sleep=lambda s: None)
    except realtime.requests.exceptions.ReadTimeout:
        assert len(calls) == realtime.ROUNDS * realtime.HEDGE
        return
    raise AssertionError("should raise after all rounds")


class _Html(_Resp):
    status_code = 200
    text = "<html>系統繁忙 busy-page</html>"

    def json(self):
        raise ValueError("Expecting value")


def test_non_json_response_logs_status_and_body_snippet(capsys):
    n = []

    def get(url, params=None, headers=None, timeout=None):
        n.append(1)
        return _Html() if len(n) <= 3 else _Resp()

    q = realtime.fetch_quotes(["2330"], get=get, sleep=lambda s: None)
    out = capsys.readouterr().out
    assert "t00" in q and "非 JSON" in out and "HTTP 200" in out and "busy-page" in out

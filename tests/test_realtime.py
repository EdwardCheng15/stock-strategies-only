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
            return {"msgArray": []}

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


def test_fetch_retries_after_timeouts():
    calls, sleeps = [], []

    def flaky(url, params=None, headers=None, timeout=None):
        calls.append(timeout)
        if len(calls) < 3:
            raise realtime.requests.exceptions.ReadTimeout("slow")
        return _Resp()

    q = realtime.fetch_quotes(["2330"], get=flaky, sleep=sleeps.append)
    assert "t00" in q and len(calls) == 3 and calls[0] >= 15 and len(sleeps) == 2


def test_fetch_raises_after_all_retries():
    def dead(url, params=None, headers=None, timeout=None):
        raise realtime.requests.exceptions.ReadTimeout("slow")

    try:
        realtime.fetch_quotes(["2330"], get=dead, sleep=lambda s: None)
    except realtime.requests.exceptions.ReadTimeout:
        return
    raise AssertionError("should raise after retries")


def test_retry_log_shows_elapsed_and_status(capsys):
    class Bad:
        status_code = 503

        def raise_for_status(self):
            raise realtime.requests.exceptions.HTTPError("503", response=self)

    n = []

    def get(url, params=None, headers=None, timeout=None):
        n.append(1)
        return Bad() if len(n) == 1 else _Resp()

    realtime.fetch_quotes(["2330"], get=get, sleep=lambda s: None)
    out = capsys.readouterr().out
    assert "HTTP 503" in out and "秒" in out

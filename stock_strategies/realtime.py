"""證交所 MIS 即時報價（上市 tse_、上櫃 otc_、加權指數 tse_t00）。

欄位：o 開盤、z 最新（'-' = 當下無成交）、y 昨收、u 漲停、w 跌停、v 累計量（張）、
a / b 五檔賣價 / 買價（'_' 分隔）、d 日期 YYYYMMDD。
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import requests

MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
BATCH = 50
# MIS 在盤中（尤其開盤瞬間）常常很慢：實測約三分之一的請求會卡住不回應。
# 做法：每一輪同時發 HEDGE 個相同請求，取最先成功的；整輪都失敗才等 ROUND_WAIT 秒再來一輪，最多 ROUNDS 輪
# （最壞約 ROUNDS × (TIMEOUT + ROUND_WAIT) ≈ 1.5 分鐘）。
TIMEOUT = 10
HEDGE = 3
ROUNDS = 8
ROUND_WAIT = 2


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _first(v) -> float | None:
    """五檔第一個有效價（略過市價單的 0.0000）。"""
    if not v or v == "-":
        return None
    for x in str(v).split("_"):
        f = _num(x)
        if f is not None:
            return f
    return None


@dataclass
class Quote:
    stock_id: str
    name: str
    date: str
    open: float | None
    last: float | None
    prev_close: float | None
    limit_up: float | None
    limit_down: float | None
    volume_lots: float | None
    best_ask: float | None
    best_bid: float | None

    @property
    def price(self) -> float | None:
        """最新成交價；當下無成交時用最佳買價，再沒有就用開盤價。"""
        return self.last or self.best_bid or self.open


def parse_quotes(payload: dict) -> dict[str, Quote]:
    out = {}
    for m in payload.get("msgArray") or []:
        sid = str(m.get("c", "")).strip()
        if not sid:
            continue
        out[sid] = Quote(
            stock_id=sid, name=str(m.get("n", "")), date=str(m.get("d", "")),
            # z='-' 代表這一刻沒有成交；改用 trade.z（最後一筆成交），不要用買價冒充成交價
            open=_num(m.get("o")), last=_num(m.get("z")) or _num((m.get("trade") or {}).get("z")),
            prev_close=_num(m.get("y")),
            limit_up=_num(m.get("u")), limit_down=_num(m.get("w")), volume_lots=_num(m.get("v")),
            best_ask=_first(m.get("a")), best_bid=_first(m.get("b")),
        )
    return out


def _attempt(get, chans: list[str]):
    """單一請求。回傳 (資料或 None, 例外或 None, 耗時秒)；空的 msgArray 也算失敗。"""
    t0 = time.monotonic()
    try:
        r = get(MIS_URL, params={"ex_ch": "|".join(chans), "json": 1, "delay": 0},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=TIMEOUT)
        r.raise_for_status()
        try:
            data = r.json()
        except ValueError as e:  # MIS 過載時會回 HTML 錯誤頁：留下狀態碼與開頭，之後才查得出原因
            raise ValueError(f"非 JSON（HTTP {r.status_code}）：{r.text[:80]!r}") from e
        if not data.get("msgArray"):
            raise ValueError("empty msgArray")
        return data, None, time.monotonic() - t0
    except (requests.exceptions.RequestException, ValueError) as e:
        return None, e, time.monotonic() - t0


def _describe(e: Exception, secs: float) -> str:
    status = getattr(getattr(e, "response", None), "status_code", None)
    return (f"{type(e).__name__} {secs:.1f}秒" + (f" HTTP {status}" if status else "")
            + (f" {e}" if isinstance(e, ValueError) else ""))


def _get_json(get, chans: list[str], sleep) -> dict:
    last: Exception | None = None
    for rnd in range(1, ROUNDS + 1):
        ex = ThreadPoolExecutor(HEDGE)
        try:
            futs = [ex.submit(_attempt, get, chans) for _ in range(HEDGE)]
            fails = []
            for f in as_completed(futs):
                data, err, secs = f.result()
                if data is not None:
                    return data
                last = err
                fails.append(_describe(err, secs))
        finally:
            ex.shutdown(wait=False, cancel_futures=True)  # 還在等待的請求最多再等 TIMEOUT 秒自然結束
        print(f"  MIS 第 {rnd} 輪全部失敗（{'；'.join(fails)}）" + (f"，{ROUND_WAIT} 秒後再試" if rnd < ROUNDS else "，放棄"))
        if rnd < ROUNDS:
            sleep(ROUND_WAIT)
    raise last  # type: ignore[misc]


def fetch_quotes(ids: list[str], get=requests.get, sleep=time.sleep) -> dict[str, Quote]:
    """每檔同時查 tse_ 與 otc_（以有回傳者為準），另加加權指數 t00；每請求 ≤ 50 個代碼，逾時重試。"""
    chans = ["tse_t00.tw"] + [f"{ex}_{sid}.tw" for sid in dict.fromkeys(ids) for ex in ("tse", "otc")]
    out: dict[str, Quote] = {}
    for i in range(0, len(chans), BATCH):
        out.update(parse_quotes(_get_json(get, chans[i:i + BATCH], sleep)))
    return out

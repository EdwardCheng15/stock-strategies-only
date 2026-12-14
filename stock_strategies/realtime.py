"""證交所 MIS 即時報價（上市 tse_、上櫃 otc_、加權指數 tse_t00）。

欄位：o 開盤、z 最新（'-' = 當下無成交）、y 昨收、u 漲停、w 跌停、v 累計量（張）、
a / b 五檔賣價 / 買價（'_' 分隔）、d 日期 YYYYMMDD。
"""
from __future__ import annotations

from dataclasses import dataclass

import requests

MIS_URL = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
BATCH = 50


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


def fetch_quotes(ids: list[str], get=requests.get) -> dict[str, Quote]:
    """每檔同時查 tse_ 與 otc_（以有回傳者為準），另加加權指數 t00；每請求 ≤ 50 個代碼。"""
    chans = ["tse_t00.tw"] + [f"{ex}_{sid}.tw" for sid in dict.fromkeys(ids) for ex in ("tse", "otc")]
    out: dict[str, Quote] = {}
    for i in range(0, len(chans), BATCH):
        r = get(MIS_URL, params={"ex_ch": "|".join(chans[i:i + BATCH]), "json": 1, "delay": 0},
                headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        r.raise_for_status()
        out.update(parse_quotes(r.json()))
    return out

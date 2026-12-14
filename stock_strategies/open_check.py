"""開盤檢查的純邏輯：清單組裝、判斷規則、訊息格式、Performance 欄位（不打網路，方便測試）。"""
from __future__ import annotations

from .portfolio_guard import is_core_holding
from .realtime import Quote

GAP_UP = 0.035
NIGHT_MIN = 0.5          # 夜盤漲跌幅絕對值至少這麼大，才比對方向
WATCH_VOL_MIN = 0.5      # WATCH 盤中量能 ≥ 20 日均量的一半才算放量


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


# ---------- 清單 ----------
def buy_list(perf: list[dict], signals: list[dict], batch_day: str) -> tuple[list[dict], bool]:
    """BUY 清單：Performance 中盤前確認者；盤前沒跑（premarket 全空）就退回 Signals 當批 BUY。"""
    sig = {str(s.get("stock_id")): s for s in signals if str(s.get("date")) == batch_day}
    rows = [r for r in perf if str(r.get("signal_date")) == batch_day and str(r.get("kind", "BUY")).upper() == "BUY"]
    marked = [r for r in rows if str(r.get("premarket", "")).strip()]
    fallback = not marked
    if fallback:
        picks = [s for s in sig.values() if s.get("action") == "BUY"]
        ids = [str(s.get("stock_id")) for s in picks]
        perf_by = {}
    else:
        picks = [r for r in marked if str(r.get("premarket")).startswith("確認")]
        ids = [str(r.get("stock_id")) for r in picks]
        perf_by = {str(r.get("stock_id")): r for r in picks}
    out = []
    for sid in ids:
        s = sig.get(sid, {})
        entry = _f(s.get("entry_price"))
        gap = _f(perf_by.get(sid, {}).get("gap_cap")) or (round(entry * (1 + GAP_UP), 2) if entry else None)
        out.append({"stock_id": sid, "name": s.get("name") or perf_by.get(sid, {}).get("name", ""),
                    "gap_cap": gap, "stop_price": _f(s.get("stop_loss_price")),
                    "signal_score": _f(s.get("signal_score")) or 0.0,
                    "position_size_pct": _f(s.get("position_size_pct"))})
    return out, fallback


def watch_list(signals: list[dict], batch_day: str, n: int = 6) -> list[dict]:
    rows = [s for s in signals if str(s.get("date")) == batch_day and s.get("action") == "WATCH"]
    rows.sort(key=lambda s: _f(s.get("signal_score")) or 0.0, reverse=True)
    return [{"stock_id": str(s.get("stock_id")), "name": s.get("name", "")} for s in rows[:n]]


# ---------- 判斷 ----------
def judge_buy(q: Quote | None, gap_cap: float | None, stop_price: float | None) -> str:
    if q is None or q.open is None:
        return "尚無成交價"
    if q.limit_up and q.open >= q.limit_up and q.best_ask is None:
        return "無法成交"
    if gap_cap and q.open > gap_cap:
        return "跳空放棄"
    if stop_price and q.open <= stop_price:
        return "跌破停損"
    return "可進場"


def holding_stop(pos: dict, be_pct: float) -> float:
    cost = _f(pos.get("avg_cost")) or 0.0
    peak = _f(pos.get("peak_price")) or cost
    if peak >= cost * (1 + be_pct):
        return cost
    return round(cost * (1 - (_f(pos.get("stop_pct")) or 0.08)), 2)


def holding_alerts(positions: list[dict], quotes: dict[str, Quote], be_pct: float) -> list[dict]:
    out = []
    for p in positions:
        sid = str(p.get("stock_id"))
        q = quotes.get(sid)
        if is_core_holding(sid) or q is None or q.open is None:
            continue
        stop = holding_stop(p, be_pct)
        if stop and q.open <= stop:
            out.append({"stock_id": sid, "name": p.get("name", ""), "open": q.open, "stop": stop,
                        "pct_below": (stop - q.open) / stop * 100})
    return out


def night_mismatch(night_pct: float | None, taiex_open_pct: float | None) -> str | None:
    if night_pct is None or taiex_open_pct is None or abs(night_pct) < NIGHT_MIN:
        return None
    if night_pct * taiex_open_pct < 0:
        return "開盤與夜盤方向相反"
    return None


def vol_ratio(volume_lots: float | None, avg20_shares: float | None) -> float | None:
    if not volume_lots or not avg20_shares:
        return None
    return volume_lots * 1000 / avg20_shares


def fades(rows: list[dict], quotes: dict[str, Quote]) -> list[dict]:
    out = []
    for r in rows:
        q = quotes.get(str(r.get("stock_id")))
        if q is None or q.open is None or q.price is None:
            continue
        if q.price < q.open:
            out.append({"stock_id": r["stock_id"], "name": r.get("name", ""), "open": q.open, "price": q.price,
                        "below_prev": bool(q.prev_close and q.price < q.prev_close)})
    return out


def watch_triggers(watch: list[dict], quotes: dict[str, Quote], hist: dict[str, dict]) -> list[str]:
    out = []
    for w in watch:
        sid = w["stock_id"]
        q, h = quotes.get(sid), hist.get(sid, {})
        r = vol_ratio(q.volume_lots if q else None, h.get("avg20"))
        if q and q.price and h.get("high20") and q.price > h["high20"] and r is not None and r >= WATCH_VOL_MIN:
            out.append(sid)
    return out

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
    has_buy = any(s.get("action") == "BUY" for s in sig.values())
    fallback = not marked and has_buy  # 當批根本沒有 BUY 時不算「盤前沒跑」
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


# ---------- 訊息 ----------
VERDICT_ICON = {"可進場": "✅", "跳空放棄": "⛔", "跌破停損": "⚠️", "無法成交": "🔒", "尚無成交價": "⏳"}


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:+.2f}%"


def format_0905(ctx: dict) -> str:
    from .notify import md_safe
    lines = [f"🔔 *開盤檢查* {ctx['date']} 09:05"]
    head = f"加權開盤 {_pct(ctx.get('taiex_open_pct'))}"
    if ctx.get("night_pct") is not None:
        head += f"｜夜盤 {_pct(ctx['night_pct'])}"
    lines.append(head)
    if ctx.get("night_note"):
        lines.append(f"⚠️ {ctx['night_note']}")
    if ctx.get("exposure_note"):
        lines.append(ctx["exposure_note"])
    if ctx.get("stale_note"):
        lines.append(ctx["stale_note"])
    if ctx.get("fallback"):
        lines.append("⚠️ 今天盤前確認沒有執行，以下為盤後候選的 BUY")
    lines.append("")
    lines.append("*BUY*")
    if not ctx.get("buys"):
        lines.append("今天沒有 BUY")
    for b in ctx.get("buys", []):
        icon = VERDICT_ICON.get(b["verdict"], "•")
        detail = f"開 {b['open']}" if b.get("open") else "尚無開盤價"
        if b.get("gap_cap"):
            detail += f"（放棄價 {b['gap_cap']}）"
        if b.get("stop_price"):
            detail += f"｜停損 {b['stop_price']}"
        if b.get("vol_ratio") is not None:
            detail += f"｜量 {b['vol_ratio']:.0%} 均量"
        if b.get("alloc_note"):
            detail += f"｜{b['alloc_note']}"
        lines.append(f"{icon} {b['stock_id']} {md_safe(b['name'])} {b['verdict']}：{detail}")
    if ctx.get("holdings"):
        lines += ["", "*持股*"]
        for h in ctx["holdings"]:
            lines.append(f"⚠️ {h['stock_id']} {md_safe(h['name'])} 開 {h['open']}，低於停損 {h['stop']}（{h['pct_below']:.1f}%）；收盤仍在停損下就出場")
    if ctx.get("watch"):
        lines += ["", f"*WATCH 前 {len(ctx['watch'])}*"]
        lines.append("｜".join(f"{w['stock_id']} {md_safe(w['name'])} {_pct(w.get('open_pct'))}" for w in ctx["watch"]))
    lines += ["", "_只供參考，不會自動下單；出場仍依收盤規則_"]
    return "\n".join(lines)


def format_0930(ctx: dict) -> str | None:
    from .notify import md_safe
    if not ctx.get("fades") and not ctx.get("triggers"):
        return None
    lines = [f"🕤 *09:30 追蹤* {ctx['date']}"]
    if ctx.get("fades"):
        lines.append("*開高走低*")
        for f in ctx["fades"]:
            tail = "，已跌破昨收" if f["below_prev"] else ""
            lines.append(f"📉 {f['stock_id']} {md_safe(f['name'])} 開 {f['open']} → 現 {f['price']}{tail}")
    if ctx.get("triggers"):
        lines.append("*WATCH 盤中站上 20 日高且放量（可能明天轉 BUY）*")
        lines.append("、".join(f"{t['stock_id']} {md_safe(t['name'])}" for t in ctx["triggers"]))
    return "\n".join(lines)


# ---------- Performance ----------
def mark_perf(perf: list[dict], batch_day: str, phase: str, quotes: dict[str, Quote], extra: dict) -> int:
    """把開盤資料寫到當批紀錄（任何 kind）。0905：開盤價、判斷（只 BUY）、量比、加權與夜盤；0930：09:30 價與是否走弱。"""
    n = 0
    for r in perf:
        if str(r.get("signal_date")) != batch_day:
            continue
        q = quotes.get(str(r.get("stock_id")))
        if q is None or q.open is None:
            continue
        if phase == "0905":
            if _f(r.get("open_px")) is not None:
                continue  # 已記錄過（例如重跑或過期清單），不覆蓋
            r["open_px"] = q.open
            sid = str(r.get("stock_id"))
            if str(r.get("kind", "BUY")).upper() == "BUY" and sid in extra.get("verdicts", {}):
                r["open_check"] = extra["verdicts"][sid]
            ratio = extra.get("vol_ratios", {}).get(sid)
            if ratio is not None:
                r["open_vol_ratio"] = round(ratio, 3)
            for k in ("taiex_open_pct", "night_pct"):
                if extra.get(k) is not None:
                    r[k] = round(extra[k], 2)
        else:
            if _f(r.get("open_px")) is None:
                r["open_px"] = q.open
            if q.price is not None:
                r["px_0930"] = q.price
                r["fade_0930"] = bool(q.price < (_f(r.get("open_px")) or q.open))
        n += 1
    return n

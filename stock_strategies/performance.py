"""訊號效度追蹤（成績單）——用與回測、持倉健檢相同的出場規則追蹤每個 BUY

每個盤後 BUY 都假設「隔天開盤進場」，之後逐日依實盤規則判斷出場：
- 開盤高於放棄價（昨收 × (1 + max_gap_up_pct)）→ 記為「放棄（跳空）」，不計入績效；
  但仍以開盤價假設進場、照同樣規則算出假設報酬，另外統計，用來檢驗放棄線
- 收盤 ≤ 防守價 → 隔天開盤出場（防守價：初始 = 進場價 × (1 - ATR 停損)；
  收盤波段高點達 +6% 後上移到進場價 = 保本）
- 已保本且收盤跌破出場均線（預設月線）→ 隔天開盤停利出場
- 持有滿 max_hold_days 仍未出場 → 當天收盤出場
報酬扣除來回成本（round_trip_cost）。T+5/T+10/T+20 收盤報酬保留作參考。

另外：
- 被濾網擋下的訊號（kind=BLOCKED）也用同樣規則追蹤，統計時與 BUY 分開，用來檢驗濾網有沒有用。
- alpha_t5 / alpha_t20 / alpha_exit：同期間個股報酬減去 0050 報酬（百分點），看選股有沒有贏過大盤 ETF。
- 月線基準（kind=BASELINE）：觀察名單中「今天剛站上上揚月線」的股票，不管評分一律記一筆，
  用同樣規則追蹤。系統 BUY 要長期贏過它，評分才算有用。同一檔還在追蹤中就不重複記。
- WATCH 影子（kind=WATCH）：每天 WATCH（不含被濾網擋下的）分數前 6 名，用同樣規則追蹤，
  檢驗「從 WATCH 升級成 BUY」的條件有沒有挑到更好的股票。同一檔還在追蹤中就不重複記。
"""

from datetime import datetime

import numpy as np
import pandas as pd

from .data import get_price_history
from .loader import merge_params
from .risk import stop_pct_for_prices

CHECKPOINTS = (5, 10, 20)
ALPHA_CHECKPOINTS = (5, 20)
BENCHMARK = "0050"
BUY = "BUY"
BLOCKED = "BLOCKED"
BASELINE = "BASELINE"
WATCH = "WATCH"
WATCH_TOP_N = 6  # 與盤前清單「觀察 前 6 名」一致
DONE = "完成"
SKIPPED = "放棄（跳空）"
TRACKING = "追蹤中"


def _parse_float(v):
    try:
        f = float(v)
        return f if np.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _simulate_exit(px: pd.DataFrame, entry_iloc: int, entry: float, stop: float, p: dict):
    """回傳 (exit_iloc, exit_price, reason)；資料還不夠判斷時回 None。與 backtest._trailing_exit 規則一致。"""
    close = px["close"].astype(float).to_numpy()
    opens = px["open"].astype(float).to_numpy()
    ma = pd.Series(close).rolling(int(p.get("exit_ma_days", 20))).mean().to_numpy()
    be = float(p.get("breakeven_trigger_pct", 0.06))
    max_hold = int(p.get("max_hold_days", 120))
    n = len(close)
    peak = entry
    for j in range(entry_iloc, min(entry_iloc + max_hold, n)):
        peak = max(peak, close[j])
        breakeven = peak >= entry * (1 + be)
        active_stop = entry if breakeven else entry * (1 - stop)
        if close[j] <= active_stop:
            reason = "保本出場" if breakeven else "停損出場"
        elif breakeven and np.isfinite(ma[j]) and close[j] < ma[j]:
            reason = "破均線停利"
        else:
            continue
        if j + 1 >= n:
            return None  # 明天開盤才出場，還沒有開盤價
        px_out = opens[j + 1] if np.isfinite(opens[j + 1]) and opens[j + 1] > 0 else close[j]
        return j + 1, float(px_out), reason
    end = entry_iloc + max_hold - 1
    if end >= n:
        return None
    return end, float(close[end]), "持有到期"


def kind_of(r: dict) -> str:
    """舊紀錄沒有 kind 欄位，一律視為 BUY。"""
    k = str(r.get("kind", "")).strip().upper()
    return k if k in (BLOCKED, BASELINE, WATCH) else BUY


def _bench_frame():
    try:
        b = get_price_history(BENCHMARK, years=1)
    except Exception:
        return None
    if b is None or b.empty:
        return None
    b = b.sort_values("date").reset_index(drop=True)
    b["date_str"] = b["date"].dt.strftime("%Y-%m-%d")
    return b.drop_duplicates("date_str", keep="last").set_index("date_str")


def _bench_ret(bench, d0: str, d1: str, end_on_open: bool = False):
    """0050 從 d0 開盤到 d1 收盤（或開盤）的報酬 %；任一天沒資料回 None。"""
    if bench is None or d0 not in bench.index or d1 not in bench.index:
        return None
    o = _parse_float(bench.at[d0, "open"])
    e = _parse_float(bench.at[d1, "open" if end_on_open else "close"])
    if not o or not e:
        return None
    return (e / o - 1) * 100


def _signal_snapshot(s: dict) -> dict:
    """訊號當下的分數與觸發規則，冷凍存下來以便日後按規則分組統計。"""
    comp = s.get("components") or {}
    if not isinstance(comp, dict):
        comp = {}
    wr = _parse_float(comp.get("backtest_winrate", s.get("winrate")))
    sigs = comp.get("tech_signals") or []
    if isinstance(sigs, str):
        sigs = [x for x in sigs.split(",") if x.strip()]
    return {
        "score": s.get("signal_score", ""),
        "tech_score": comp.get("tech_score", ""),
        "bt_winrate": round(wr, 3) if wr is not None else "",
        "rules": "、".join(str(x) for x in list(sigs)[:6]),
    }


def update_performance(existing: list[dict], today_signals: list[dict]) -> list[dict]:
    """補齊舊訊號的進場、T+N 與出場結果，再附上今日新 BUY。回傳要寫回 Sheet 的完整紀錄。"""
    p = merge_params(None)
    max_gap = float(p.get("max_gap_up_pct", 0.0) or 0.0) or 0.035
    cost = float(p.get("round_trip_cost", 0.0047))
    records = [dict(r) for r in existing]
    bench = _bench_frame()

    pending: dict[str, list[dict]] = {}
    for r in records:
        st = str(r.get("status", "")).strip()
        if st in (DONE, SKIPPED) and _parse_float(r.get("ret_net")) is not None \
                and _parse_float(r.get("t20_ret")) is not None:
            continue  # 已出場（跳空放棄的是假設出場）且 T+20 也補齊才停止追蹤；缺的會用新規則補算
        sid = str(r.get("stock_id", "")).strip()
        if sid:
            pending.setdefault(sid, []).append(r)

    for sid, recs in pending.items():
        try:
            px = get_price_history(sid, years=1)
        except Exception:
            continue
        if px.empty:
            continue
        px = px.sort_values("date").reset_index(drop=True)
        px["date_str"] = px["date"].dt.strftime("%Y-%m-%d")
        idx = {d: i for i, d in enumerate(px["date_str"].tolist())}

        for r in recs:
            sig = idx.get(str(r.get("signal_date", "")).strip())
            if sig is None or sig + 1 >= len(px):
                continue
            entry_iloc = sig + 1
            entry_date = px.at[entry_iloc, "date_str"]
            r["entry_date"] = entry_date
            if not _parse_float(r.get("entry_open")):
                r["entry_open"] = round(float(px.at[entry_iloc, "open"]), 2)
            entry = _parse_float(r.get("entry_open"))
            ref = _parse_float(r.get("entry_close")) or float(px.at[sig, "close"])
            if not entry or entry <= 0:
                continue

            gap_cap = _parse_float(r.get("gap_cap")) or round(ref * (1 + max_gap), 2)
            r["gap_cap"] = gap_cap
            # 跳空超過放棄價：實際不進場，但仍以開盤價假設進場、照同樣規則追蹤，用來檢驗放棄線
            gap_skipped = entry > gap_cap
            if gap_skipped:
                r["status"] = SKIPPED

            stop = _parse_float(r.get("stop_pct"))
            if not stop or not 0 < stop < 1:
                stop = stop_pct_for_prices(px.iloc[: sig + 1], p)
                r["stop_pct"] = round(stop, 4)

            for n in CHECKPOINTS:
                if _parse_float(r.get(f"t{n}_ret")) is not None:
                    continue
                t = entry_iloc + n
                if t < len(px):
                    r[f"t{n}_date"] = px.at[t, "date_str"]
                    r[f"t{n}_close"] = round(float(px.at[t, "close"]), 2)
                    r[f"t{n}_ret"] = round((float(px.at[t, "close"]) / entry - 1) * 100, 2)
            for n in ALPHA_CHECKPOINTS:
                tr = _parse_float(r.get(f"t{n}_ret"))
                if tr is not None and _parse_float(r.get(f"alpha_t{n}")) is None:
                    br = _bench_ret(bench, entry_date, str(r.get(f"t{n}_date", "")))
                    if br is not None:
                        r[f"alpha_t{n}"] = round(tr - br, 2)

            if _parse_float(r.get("ret_net")) is None:
                out = _simulate_exit(px, entry_iloc, entry, stop, p)
                if out:
                    ex_i, ex_px, reason = out
                    r.update({
                        "exit_date": px.at[ex_i, "date_str"],
                        "exit_price": round(ex_px, 2),
                        "exit_reason": reason,
                        "ret_net": round((ex_px / entry - 1 - cost) * 100, 2),
                        "hold_days": int(ex_i - entry_iloc + 1),
                        "status": SKIPPED if gap_skipped else DONE,
                    })
            if _parse_float(r.get("ret_net")) is not None and _parse_float(r.get("alpha_exit")) is None:
                ep = _parse_float(r.get("exit_price"))
                br = _bench_ret(bench, entry_date, str(r.get("exit_date", "")), end_on_open=True)
                if ep and br is not None:
                    r["alpha_exit"] = round((ep / entry - 1) * 100 - br, 2)
            if _parse_float(r.get("ret_net")) is None and not gap_skipped:
                r["status"] = TRACKING

    today = datetime.now().strftime("%Y-%m-%d")
    keys = {(str(r.get("signal_date", "")), str(r.get("stock_id", "")), kind_of(r)) for r in records}
    baseline_open = {str(r.get("stock_id", "")) for r in records
                     if kind_of(r) == BASELINE and str(r.get("status", "")).strip() == TRACKING}
    watch_open = {str(r.get("stock_id", "")) for r in records
                  if kind_of(r) == WATCH and str(r.get("status", "")).strip() == TRACKING}

    def _add(s: dict, kind: str, reason: str) -> None:
        sig_date, sid = str(s.get("date", today)), str(s.get("stock_id", ""))
        if (sig_date, sid, kind) in keys:
            return
        keys.add((sig_date, sid, kind))
        entry_close = _parse_float(s.get("entry_price"))
        stop_pct = _parse_float(s.get("stop_loss_pct"))
        records.append({
            "signal_date": sig_date,
            "stock_id": sid,
            "name": s.get("name", ""),
            "kind": kind,
            "block_reason": reason,
            **_signal_snapshot(s),
            "entry_close": s.get("entry_price", ""),
            "gap_cap": round(entry_close * (1 + max_gap), 2) if entry_close else "",
            "stop_pct": round(stop_pct / 100, 4) if stop_pct else "",
            "status": TRACKING,
        })

    for s in today_signals:
        if s.get("action") == "BUY":
            alloc = _parse_float(s.get("allocated_size_pct"))
            _add(s, BUY, "水位已滿（仍追蹤）" if alloc is not None and alloc <= 0 else "")
        elif s.get("blocked_by"):
            _add(s, BLOCKED, str(s.get("blocked_by")))

        trend = s.get("trend")
        sid = str(s.get("stock_id", ""))
        if isinstance(trend, dict) and trend.get("ma20_entry") and sid not in baseline_open:
            _add(s, BASELINE, "")
            baseline_open.add(sid)

    watch = [s for s in today_signals if s.get("action") == "WATCH" and not s.get("blocked_by")]
    watch.sort(key=lambda s: _parse_float(s.get("signal_score")) or 0.0, reverse=True)
    for s in watch[:WATCH_TOP_N]:
        sid = str(s.get("stock_id", ""))
        if sid not in watch_open:
            _add(s, WATCH, "")
            watch_open.add(sid)
    return records


def mark_premarket(records: list[dict], batch_day: str, confirmed: dict) -> int:
    """把隔天盤前確認的結果寫到對應的紀錄（premarket 欄）。回傳更新筆數。"""
    verdict = {}
    for s in confirmed.get("buys", []):
        notes = s.get("confirm_notes") or []
        verdict[str(s.get("stock_id", ""))] = "確認" + (f"（{' / '.join(notes)[:60]}）" if notes else "")
    for s in confirmed.get("downgraded", []):
        verdict[str(s.get("stock_id", ""))] = "暫緩：" + " / ".join(s.get("confirm_notes") or [])[:60]
    n = 0
    for r in records:
        if str(r.get("signal_date", "")) == batch_day and kind_of(r) == BUY:
            v = verdict.get(str(r.get("stock_id", "")))
            if v and r.get("premarket") != v:
                r["premarket"] = v
                n += 1
    return n


def blocked_summary(records: list[dict]) -> dict:
    """被擋下的訊號按原因分組：已出場筆數、平均報酬。平均 > 0 代表這條濾網可能擋掉了賺錢的機會。"""
    groups: dict[str, list[float]] = {}
    for r in records:
        if kind_of(r) != BLOCKED or str(r.get("status", "")).strip() != DONE:
            continue
        v = _parse_float(r.get("ret_net"))
        if v is None:
            continue
        groups.setdefault(str(r.get("block_reason", "") or "其他"), []).append(v)
    return {k: {"count": len(v), "avg_ret": round(float(np.mean(v)), 2),
                "winrate": round(sum(1 for x in v if x > 0) / len(v) * 100, 1)}
            for k, v in groups.items()}


def baseline_summary(records: list[dict]) -> dict:
    """月線基準影子訊號的成績，用來跟系統 BUY 比較。"""
    return shadow_summary(records, BASELINE)


def shadow_summary(records: list[dict], kind: str) -> dict:
    """影子訊號（月線基準、WATCH）的成績：已出場筆數、平均報酬、勝率、相對 0050、追蹤中。"""
    base = [r for r in records if kind_of(r) == kind]
    done = [r for r in base
            if str(r.get("status", "")).strip() == DONE and _parse_float(r.get("ret_net")) is not None]
    rets = [_parse_float(r.get("ret_net")) for r in done]
    alphas = [a for a in (_parse_float(r.get("alpha_exit")) for r in done) if a is not None]
    tracking = sum(1 for r in base if str(r.get("status", "")).strip() == TRACKING)
    if not rets:
        return {"count": 0, "tracking": tracking}
    return {
        "count": len(rets),
        "avg_ret": round(float(np.mean(rets)), 2),
        "winrate": round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1),
        "avg_alpha": round(float(np.mean(alphas)), 2) if alphas else None,
        "tracking": tracking,
    }


def gap_skipped_summary(records: list[dict]) -> dict:
    """BUY 因開盤跳空放棄、但假設用開盤價追進的成績。平均 ≤ 0 代表放棄線擋對了。"""
    rets = [_parse_float(r.get("ret_net")) for r in records
            if kind_of(r) == BUY and str(r.get("status", "")).strip() == SKIPPED]
    rets = [x for x in rets if x is not None]
    if not rets:
        return {"count": 0}
    return {"count": len(rets), "avg_ret": round(float(np.mean(rets)), 2),
            "winrate": round(sum(1 for x in rets if x > 0) / len(rets) * 100, 1)}


def summary(records: list[dict]) -> dict:
    """統計已出場的 BUY 訊號（不含開盤跳空放棄的、不含被濾網擋下的、不含月線基準）。"""
    blocked = blocked_summary(records)
    baseline = baseline_summary(records)
    watch = shadow_summary(records, WATCH)
    gap_skipped = gap_skipped_summary(records)
    records = [r for r in records if kind_of(r) == BUY]
    done = [r for r in records
            if str(r.get("status", "")).strip() == DONE and _parse_float(r.get("ret_net")) is not None]
    rets = [_parse_float(r.get("ret_net")) for r in done]
    skipped = sum(1 for r in records if str(r.get("status", "")).strip() == SKIPPED)
    tracking = sum(1 for r in records if str(r.get("status", "")).strip() == TRACKING)
    alphas = [_parse_float(r.get("alpha_exit")) for r in done]
    alphas = [a for a in alphas if a is not None]
    if not rets:
        return {"count": 0, "skipped": skipped, "tracking": tracking, "blocked": blocked, "baseline": baseline,
                "gap_skipped": gap_skipped, "watch": watch}
    wins = [x for x in rets if x > 0]
    losses = [-x for x in rets if x <= 0]
    reasons: dict[str, int] = {}
    for r in done:
        k = str(r.get("exit_reason", "") or "其他")
        reasons[k] = reasons.get(k, 0) + 1
    return {
        "count": len(rets),
        "winrate": round(len(wins) / len(rets) * 100, 1),
        "avg_ret": round(float(np.mean(rets)), 2),
        "payoff": round(float(np.mean(wins) / np.mean(losses)), 2) if wins and losses else None,
        "avg_hold": round(float(np.mean([_parse_float(r.get("hold_days")) or 0 for r in done])), 1),
        "reasons": reasons,
        "skipped": skipped,
        "tracking": tracking,
        "avg_alpha": round(float(np.mean(alphas)), 2) if alphas else None,
        "blocked": blocked,
        "baseline": baseline,
        "gap_skipped": gap_skipped,
        "watch": watch,
    }

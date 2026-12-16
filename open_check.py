"""開盤檢查：週一至週五 09:05、09:30 比對 BUY / WATCH / 持股的開盤表現，推播 Telegram 並寫進 Performance。

只通知、不下單；不改既有進出場規則（持股開盤跌破停損只預警，出場仍依收盤）。
執行: uv run python open_check.py --phase 0905 [--dry-run]
      uv run python open_check.py --phase 0930 [--dry-run]
"""
import argparse
import sys
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from stock_strategies import open_check as oc
from stock_strategies.night_session import get_night_session
from stock_strategies.notify import send_telegram
from stock_strategies.portfolio_guard import load_positions
from stock_strategies.premarket_confirm import latest_batch, staleness_note
from stock_strategies.realtime import fetch_quotes
from stock_strategies.sheet import read_latest_signals, read_performance, write_performance

FAIL_MSG = "⚠️ 開盤資料取得失敗（{err}），今天請自行確認開盤價與放棄價"


def today_str() -> str:
    return datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y%m%d")


def allocate_note(buys: list[dict]) -> str:
    """第 4 項：依當下持股重算水位與同產業上限（沿用盤前的 _allocate）。"""
    from premarket import _allocate
    for b in buys:
        b.setdefault("position_pct", b.get("position_size_pct"))
    return _allocate(buys)


def price_stats(ids: list[str]) -> dict[str, dict]:
    """20 日均量（股）與前 20 日最高收盤（不含今天），抓不到的略過。"""
    from stock_strategies.data import get_price_history
    today = datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d")
    out = {}
    for sid in ids:
        try:
            px = get_price_history(sid, years=1)
            px = px[px["date"].dt.strftime("%Y-%m-%d") < today].tail(20)
            if len(px) == 20:
                out[sid] = {"avg20": float(px["volume"].mean()), "high20": float(px["close"].max())}
        except Exception as e:  # noqa: BLE001
            print(f"  {sid} 歷史資料略過：{type(e).__name__}", file=sys.stderr)
    return out


def _pct(q):
    return (q.open / q.prev_close - 1) * 100 if q and q.open and q.prev_close else None


def _out(text: str | None, dry: bool) -> None:
    if not text:
        return
    if dry:
        print(text)
    else:
        send_telegram(text)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["0905", "0930"], required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    stage = "讀取 Google Sheets"
    try:
        batch_day, batch = latest_batch(read_latest_signals(limit=300))
        perf = read_performance()
        positions = load_positions()
        buys, fallback = oc.buy_list(perf, batch, batch_day)
        watch = oc.watch_list(batch, batch_day)
        # 當批所有 Performance 紀錄（BUY／BLOCKED／BASELINE）都要開盤價，才能比較各組
        batch_ids = [str(r.get("stock_id")) for r in perf if str(r.get("signal_date")) == batch_day]
        ids = ([b["stock_id"] for b in buys] + [w["stock_id"] for w in watch] + batch_ids
               + [str(p.get("stock_id")) for p in positions])
        stage = "抓取即時報價"
        quotes = fetch_quotes(ids)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()  # 完整錯誤留在 journalctl
        _out(FAIL_MSG.format(err=f"{stage}：{type(e).__name__}"), a.dry_run)
        return 0

    t00 = quotes.get("t00")
    if t00 is None:  # 假日時 MIS 仍會回傳加權（日期是前一交易日）；完全沒有 = 抓取失敗
        _out(FAIL_MSG.format(err="報價為空"), a.dry_run)
        return 0
    if t00.date != today_str():
        print("今天不是交易日（或報價尚未更新），略過")
        return 0

    today = datetime.strptime(today_str(), "%Y%m%d").date()
    stale = staleness_note(batch_day, today=today)
    stats = price_stats([b["stock_id"] for b in buys] + [w["stock_id"] for w in watch])
    if a.phase == "0905":
        night = get_night_session()
        night_pct = night.get("pct") if night else None
        taiex_pct = _pct(t00)
        verdicts, ratios = {}, {}
        for b in buys:
            qb = quotes.get(b["stock_id"])
            b["verdict"] = verdicts[b["stock_id"]] = oc.judge_buy(qb, b["gap_cap"], b["stop_price"])
            b["open"] = qb.open if qb else None
            b["vol_ratio"] = ratios[b["stock_id"]] = oc.vol_ratio(qb.volume_lots if qb else None,
                                                                    stats.get(b["stock_id"], {}).get("avg20"))
        ready = [b for b in buys if b["verdict"] == "可進場"]
        ctx = {"date": datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d"),
               "taiex_open_pct": taiex_pct, "night_pct": night_pct,
               "night_note": oc.night_mismatch(night_pct, taiex_pct), "fallback": fallback,
               "exposure_note": allocate_note(ready) if ready else "", "stale_note": stale,
               "buys": buys, "holdings": oc.holding_alerts(positions, quotes, _be_pct()),
               "watch": [dict(w, open_pct=_pct(quotes.get(w["stock_id"]))) for w in watch]}
        for b in ready:
            if b.get("industry_capped"):
                b["alloc_note"] = "同產業上限，不建議加倉"
            elif b.get("allocated_size_pct") == 0:
                b["alloc_note"] = "額度已滿，不建議加倉"
        _out(oc.format_0905(ctx), a.dry_run)
        extra = {"verdicts": verdicts, "vol_ratios": ratios, "taiex_open_pct": taiex_pct, "night_pct": night_pct}
    else:
        triggers = set(oc.watch_triggers(watch, quotes, stats))
        ctx = {"date": datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y-%m-%d"),
               "fades": oc.fades(buys, quotes), "triggers": [w for w in watch if w["stock_id"] in triggers]}
        _out(oc.format_0930(ctx), a.dry_run)
        extra = {}

    if stale:
        print(f"清單過期，不寫 Performance：{stale}")
    elif not a.dry_run:
        try:
            perf = read_performance()  # 寫入前重讀，避免蓋掉其他排程剛寫的資料
            if oc.mark_perf(perf, batch_day, a.phase, quotes, extra):
                write_performance(perf)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️ Performance 寫入失敗：{e}", file=sys.stderr)
    return 0


def _be_pct() -> float:
    from stock_strategies.loader import merge_params
    return float(merge_params(None).get("breakeven_trigger_pct", 0.06))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

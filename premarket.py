"""盤前「今日最終清單」（兩段式推播第二段，每個交易日 08:00 前後執行）

流程：
  1. 讀 Signals 分頁最新一批盤後候選
  2. 抓昨晚台指期夜盤、美股隔夜收盤
  3. 依夜盤與美股風險確認 BUY（大跌/強警示 → 暫緩；警示 → 收緊追價上限），
     再依候選股所屬的美股供應鏈判斷（逆風／強逆風 → 提醒等止穩；強順風 → 開高不追）
  4. 依目前庫存與 TOTAL_CAPITAL 分配建議部位
  5. 推兩則：今日最終清單（含美股指數、候選股 × 美股推估與供應鏈）→ 持倉健檢與資金水位

執行: uv run python premarket.py
"""

import os
import sys
import time
from datetime import datetime

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from stock_strategies.night_session import get_night_session
from stock_strategies.sheet import read_latest_signals
from stock_strategies.notify import send_telegram
from stock_strategies.us_market import fetch_us_stats, get_us_risk, get_us_market_summary
from stock_strategies.premarket_confirm import (
    latest_batch,
    staleness_note,
    confirm_candidates,
    format_final_list,
    _num,
)


REQUIRED_ENV = [
    "FINMIND_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GOOGLE_SHEET_ID",
    "GOOGLE_CREDS_JSON",
]


def _allocate(buys: list[dict]) -> str:
    """依目前庫存（投入成本）、TOTAL_CAPITAL 與大盤狀態（站上月線 70%／跌破 40%）分配部位。
    回傳要放在清單開頭的資金水位說明。"""
    try:
        from stock_strategies.portfolio_guard import load_positions, allocate_buy_signals, strategy_cost, load_industry_map
        from stock_strategies.market import get_market_state
        for b in buys:
            b["position_size_pct"] = _num(b.get("position_pct"), 15.0)
        cap = float(os.environ.get("TOTAL_CAPITAL", "200000") or 200000)
        market = get_market_state()
        max_exp = 70.0 if market.get("bullish", True) else 40.0
        positions = load_positions()
        used = strategy_cost(positions)  # 核心持股（CORE_HOLDINGS，預設 0050）不計入策略水位
        used_pct = used / cap * 100 if cap > 0 else 0.0
        # Signals 分頁沒有存策略類型，題材集中度上限在盤後已檢查過，這裡只控總曝險
        allocate_buy_signals(buys, positions, total_capital=cap,
                             max_total_exposure_pct=max_exp, max_archetype_exposure_pct=100.0,
                             industry_of=load_industry_map())
        weak = "（大盤跌破月線）" if max_exp < 70 else ""
        if buys and used_pct >= max_exp:
            return (f"⛔ 策略持股成本佔總資金 {used_pct:.0f}%，已超過{weak}上限 {max_exp:.0f}%，"
                    f"今天不建議新買；先依持倉健檢處理既有部位")
        return f"💰 策略持股成本（不含核心持股）佔總資金 {used_pct:.0f}%｜上限 {max_exp:.0f}%{weak}｜剩餘可配置 {max(0.0, max_exp - used_pct):.0f}%"
    except Exception as e:
        print(f"⚠️ 部位分配略過: {e}", file=sys.stderr)
        for b in buys:
            b["allocated_size_pct"] = None
        return f"⚠️ 部位分配失敗（{type(e).__name__}），以下部位請自行依資金水位判斷"


def main():
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        print(f"❌ 缺少環境變數: {missing}", file=sys.stderr)
        sys.exit(1)

    print(f"[{datetime.now()}] 取得台指期夜盤...")
    night = get_night_session()
    print(f"  → {night['date']} 夜盤 {night['pct']:+.2f}% ({night['label']})" if night else "  → 夜盤資料暫時取不到")

    print("讀取盤後候選...")
    try:
        signals = read_latest_signals(limit=300)
    except Exception as e:
        print(f"⚠️ 讀取訊號失敗: {e}", file=sys.stderr)
        signals = []
    batch_day, batch = latest_batch(signals)
    print(f"  → 最新候選日 {batch_day or '無'}，{len(batch)} 筆")

    print("取得美股隔夜表現...")
    us_stats, us_err = fetch_us_stats()
    if us_err:
        print(f"  → {us_err}")
    us_risk = get_us_risk(us_stats)
    print(f"  → 美股風險等級 {us_risk['level']}")

    print("取得上市櫃重大訊息...")
    try:
        from stock_strategies.material_news import fetch_material_news
        material = fetch_material_news()
    except Exception as e:
        material = {"by_stock": {}, "ok": False, "note": f"⚠️ 重大訊息檢查失敗（{type(e).__name__}），今天沒有檢查"}
    print(f"  → 命中 {len(material['by_stock'])} 檔{'；' + material['note'] if material.get('note') else ''}")

    confirmed = confirm_candidates(batch, night, us_risk, us_stats, material=material)
    exposure_note = _allocate(confirmed["buys"])

    # 把盤前確認結果寫回 Performance（premarket 欄），之後可比較「確認」與「暫緩」兩組的實際報酬
    try:
        from stock_strategies.performance import mark_premarket
        from stock_strategies.sheet import read_performance, write_performance
        if batch_day:
            perf = read_performance()
            n = mark_premarket(perf, batch_day, confirmed)
            if n:
                write_performance(perf)
                print(f"  → Performance 已標記 {n} 筆盤前確認結果")
    except Exception as e:
        print(f"⚠️ Performance 盤前標記略過: {e}", file=sys.stderr)
    print(f"  → 可執行 BUY {len(confirmed['buys'])}，暫緩 {len(confirmed['downgraded'])}")

    print("發送 Telegram：今日最終清單...")
    stale = staleness_note(batch_day)
    send_telegram(format_final_list(confirmed, batch_day, night, us_risk,
                                    "\n".join(x for x in (exposure_note, stale) if x), us_stats=us_stats))
    time.sleep(0.5)

    # 完整美股供應鏈快報預設不另外推（已併入最終清單）；需要時在 .env 設 PREMARKET_FULL_US=1
    if os.environ.get("PREMARKET_FULL_US") == "1":
        print("發送 Telegram：完整美股供應鏈快報...")
        send_telegram(get_us_market_summary(signals=batch, threshold=2.0, stats=us_stats).lstrip("\n"))
        time.sleep(0.5)

    # 持倉移動停利健檢與資金水位（save=True 以更新波段最高價）
    try:
        from stock_strategies.portfolio_guard import load_positions
        from stock_strategies.vision_audit import audit_positions
        cur_pos = load_positions()
        if cur_pos:
            print("發送 Telegram：持倉健檢...")
            send_telegram(audit_positions(cur_pos, save=True, material=material))
    except Exception as e:
        print(f"⚠️ 持倉健檢推播失敗: {e}", file=sys.stderr)

    print("✅ 完成")


if __name__ == "__main__":
    main()

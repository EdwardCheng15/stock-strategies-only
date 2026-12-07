"""觀察訊號 B：營收加速 ＋ 布林壓縮後帶量突破（只標記、不發 BUY）

條件（與一次性回測相同）：
- 最新「已公布」月營收 YoY > 15%，且連續 3 個月 YoY 遞增（營收月底 + 10 天才算公布，避免偷看未來）
- 前一天布林帶寬在近 120 日最低 20%（壓縮）
- 當天漲幅 ≥ 3%、成交量 ≥ 20 日均量 1.5 倍、收盤突破布林上軌

回測樣本只有約 35 筆、只涵蓋 2025–2026 多頭，所以目前只當「觀察標記」並記錄在 Performance，
累積足夠實盤紀錄後再決定要不要升級成 BUY 條件。
"""

from __future__ import annotations

from datetime import datetime

import pandas as pd

LABEL = "📈 營收加速突破"
KIND = "B訊號"


def revenue_accelerating(rev: pd.DataFrame, as_of=None, min_yoy: float = 0.15) -> tuple[bool, list[float]]:
    """rev：datasources.get_month_revenue 的結果（含 avail_date、period、yoy；yoy 為小數）。"""
    if rev is None or rev.empty or "yoy" not in rev.columns:
        return False, []
    as_of = pd.to_datetime(as_of or datetime.now())
    r = rev[rev["avail_date"] <= as_of].sort_values("period")
    yoys = r["yoy"].tail(4).tolist()
    if len(yoys) < 4 or any(pd.isna(y) for y in yoys):
        return False, []
    y = yoys
    ok = y[-1] > min_yoy and y[-1] > y[-2] > y[-3] > y[-4]
    return ok, y[-3:]


def squeeze_breakout(px: pd.DataFrame) -> bool:
    """px 需已含 bb_upper（indicators.add_indicators）。看最後一天。"""
    if px is None or len(px) < 140:
        return False
    cl = px["close"].astype(float)
    vol = px["volume"].astype(float)
    sd = cl.rolling(20).std()
    bw = (4 * sd) / cl.rolling(20).mean()
    prev_bw = bw.shift(1)
    q20 = prev_bw.rolling(120).quantile(0.2)
    upper = px["bb_upper"] if "bb_upper" in px.columns else cl.rolling(20).mean() + 2 * sd
    v20 = vol.rolling(20).mean()
    last = len(px) - 1
    try:
        return bool(
            prev_bw.iat[last] <= q20.iat[last]
            and (cl.iat[last] / cl.iat[last - 1] - 1) * 100 >= 3
            and vol.iat[last] >= 1.5 * v20.iat[last]
            and cl.iat[last] > upper.iat[last]
        )
    except (IndexError, ZeroDivisionError, TypeError):
        return False


def detect(stock_id: str, px: pd.DataFrame, as_of=None) -> dict | None:
    """符合時回 {"label", "yoy": [最近 3 個月 YoY %]}；不符合或資料不足回 None。先看價格（便宜）再看營收。"""
    if not squeeze_breakout(px):
        return None
    try:
        from .datasources import get_month_revenue
        rev = get_month_revenue(stock_id, "2018-01-01")
    except Exception:
        return None
    ok, yoys = revenue_accelerating(rev, as_of)
    if not ok:
        return None
    return {"label": LABEL, "yoy": [round(y * 100, 1) for y in yoys]}

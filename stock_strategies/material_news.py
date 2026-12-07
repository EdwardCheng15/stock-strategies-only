"""重大訊息熔斷器：抓證交所（上市）與櫃買中心（上櫃）每日重大訊息，比對主旨關鍵字。

- block（直接暫緩 BUY、持股顯示負面警示）：現金增資、私募、違約、跳票、停工、重整、會計師無法表示意見…
- warn（只提醒，請自己看內容）：減資、下修、更換會計師、資安事件…
只比對「主旨」，不比對「說明」，避免「本公司並無違約情事」這類澄清文字被誤判。
抓不到資料時不擋單，只在推播加一行提醒（fail-open），避免官方網站故障時整天沒有訊號。
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

import requests

SOURCES = {
    "上市": ["https://openapi.twse.com.tw/v1/opendata/t187ap04_L"],
    "上櫃": [
        "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O",
        "https://www.tpex.org.tw/openapi/v1/t187ap04_O",
    ],
}

BLOCK_KEYWORDS = (
    "現金增資", "辦理現增", "私募", "違約", "退票", "跳票", "喪失債信", "停工", "嚴重減產",
    "重整", "破產", "無法表示意見", "否定意見", "終止上市", "終止上櫃", "下市", "下櫃",
    "變更交易方法", "全額交割", "停止買賣", "暫停交易", "搜索", "重大損失", "停止業務",
)
WARN_KEYWORDS = (
    "減資", "下修", "更換會計師", "會計師事務所變更", "保留意見", "資安", "重大訴訟", "訴訟",
    "財務報告公告異常", "處分", "虧損",
)
# 看起來像負面、其實多半是中性/正面的主旨
SAFE_PATTERNS = ("取消辦理現金增資", "取消現金增資", "澄清", "非本公司", "子公司.*股東會")

LOOKBACK_DAYS = 4  # 週一早上要看得到上週五晚上的訊息


def _parse_date(v) -> date | None:
    s = re.sub(r"\D", "", str(v or ""))
    try:
        if len(s) == 7:   # 民國 1151207
            return date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7]))
        if len(s) == 8:
            return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return None
    return None


def _pick(row: dict, *needles: str) -> str:
    for k, v in row.items():
        if any(n in str(k) for n in needles):
            return str(v or "").strip()
    return ""


def classify(subject: str) -> str | None:
    """回傳 'block'、'warn' 或 None。"""
    if not subject:
        return None
    if any(re.search(p, subject) for p in SAFE_PATTERNS):
        return None
    if "現金減資" in subject:
        return "warn"  # 現金減資多半是退還股款給股東，不擋
    if any(k in subject for k in BLOCK_KEYWORDS):
        return "block"
    if any(k in subject for k in WARN_KEYWORDS):
        return "warn"
    return None


def parse_rows(rows: list[dict], today: date | None = None, lookback_days: int = LOOKBACK_DAYS) -> dict:
    """把 OpenAPI 回傳的列表整理成 {代號: {"level", "subjects"}}。欄位名稱容錯（中文或英文）。"""
    today = today or date.today()
    since = today - timedelta(days=lookback_days)
    out: dict[str, dict] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        sid = _pick(row, "公司代號", "代號", "CompanyCode", "Code")
        subject = _pick(row, "主旨", "Subject")
        d = _parse_date(_pick(row, "發言日期", "SpokesmanDate", "Date") or _pick(row, "出表日期"))
        if not sid or (d is not None and d < since):
            continue
        level = classify(subject)
        if not level:
            continue
        cur = out.setdefault(sid, {"level": level, "subjects": []})
        if level == "block":
            cur["level"] = "block"
        if subject not in cur["subjects"]:
            cur["subjects"].append(subject)
    return out


def fetch_material_news(timeout: int = 15, today: date | None = None) -> dict:
    """回傳 {"by_stock": {...}, "ok": bool, "note": str}。"""
    by_stock: dict[str, dict] = {}
    failed = []
    for market, urls in SOURCES.items():
        rows = None
        for url in urls:
            try:
                resp = requests.get(url, timeout=timeout, headers={"Accept": "application/json"})
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list):
                    rows = data
                    break
            except Exception:
                continue
        if rows is None:
            failed.append(market)
            continue
        for sid, hit in parse_rows(rows, today=today).items():
            cur = by_stock.setdefault(sid, {"level": hit["level"], "subjects": []})
            if hit["level"] == "block":
                cur["level"] = "block"
            cur["subjects"].extend(s for s in hit["subjects"] if s not in cur["subjects"])
    note = ""
    if failed:
        note = f"⚠️ {'、'.join(failed)}重大訊息抓取失敗，這部分今天沒有檢查，請自行留意"
    return {"by_stock": by_stock, "ok": not failed, "note": note,
            "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M")}

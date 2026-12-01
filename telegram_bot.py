"""Telegram Bot 圖片監聽器：支援純健檢模式、sync 同步更新與 /sold 減碼指令"""
from __future__ import annotations
import json, os, pathlib, tempfile, time, urllib.request
from dotenv import load_dotenv
from stock_strategies.vision_audit import audit_from_screenshot, audit_positions, reduce_positions, buy_positions
from stock_strategies.portfolio_guard import load_positions

load_dotenv()
TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

def tg_call(method: str, payload: dict | None = None) -> dict:
    url = f"https://api.telegram.org/bot{TOKEN}/{method}"
    req = urllib.request.Request(url, data=json.dumps(payload or {}).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=35) as resp:
        return json.loads(resp.read().decode("utf-8"))

def send_reply(chat_id: int | str, text: str) -> None:
    """超長自動分段；Markdown 解析失敗（股名或錯誤訊息含 _ * 等符號）時改純文字重送，避免訊息靜默消失。"""
    from stock_strategies.notify import _split_message
    for chunk in _split_message(text):
        try:
            tg_call("sendMessage", {"chat_id": chat_id, "text": chunk, "parse_mode": "Markdown"})
        except Exception as e:
            print(f"⚠️ Markdown 發送失敗，改純文字：{e}")
            tg_call("sendMessage", {"chat_id": chat_id, "text": chunk})


def handle(chat_id: str, msg: dict) -> None:
    txt = (msg.get("text") or "").strip()
    if "photo" in msg:
        cap = (msg.get("caption") or "").lower()
        want_sync = any(k in cap for k in ("sync", "同步", "我的"))
        send_reply(chat_id, "🔍 收到庫存截圖，正在解析持倉並進行移動停利健檢...")
        tmp_img = download_photo(msg["photo"][-1]["file_id"])
        try:
            send_reply(chat_id, audit_from_screenshot(tmp_img, want_sync=want_sync))
        finally:
            tmp_img.unlink(missing_ok=True)
    elif txt.startswith("/buy"):
        send_reply(chat_id, buy_positions(txt.split()[1:]))
    elif txt.startswith("/sold"):
        send_reply(chat_id, reduce_positions(txt.split()[1:]))
    elif txt.startswith("/audit"):
        send_reply(chat_id, "🩺 健檢中，約需 30 秒...")
        send_reply(chat_id, audit_positions(load_positions(), save=True))

def download_photo(file_id: str) -> pathlib.Path:
    file_path = tg_call("getFile", {"file_id": file_id})["result"]["file_path"]
    tmp = pathlib.Path(tempfile.mktemp(suffix=".jpg"))
    urllib.request.urlretrieve(f"https://api.telegram.org/file/bot{TOKEN}/{file_path}", tmp)
    return tmp

def run_polling() -> None:
    if not TOKEN:
        raise RuntimeError("請先在 .env 設定 TELEGRAM_BOT_TOKEN")
    if not ALLOWED_CHAT_ID:
        # 沒設白名單時拒絕啟動，否則任何人都能用 /buy /sold 改你的庫存
        raise RuntimeError("請先在 .env 設定 TELEGRAM_CHAT_ID（只接受這個聊天室的指令）")
    print("🤖 Telegram 庫存健檢監聽器已啟動（支援傳圖健檢、sync 同步、/sold 減碼、/audit）...")
    offset = 0
    while True:
        try:
            res = tg_call("getUpdates", {"offset": offset, "timeout": 25})
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                msg = upd.get("message") or {}
                chat_id = str(msg.get("chat", {}).get("id", ""))
                if chat_id != ALLOWED_CHAT_ID:
                    continue
                try:
                    handle(chat_id, msg)
                except Exception as e:
                    print(f"⚠️ 指令處理失敗: {e}")
                    try:
                        tg_call("sendMessage", {"chat_id": chat_id, "text": f"⚠️ 指令處理失敗：{type(e).__name__}: {str(e)[:200]}"})
                    except Exception:
                        pass
        except Exception as loop_err:
            print(f"⚠️ 輪詢異常: {loop_err}")
            time.sleep(3)

if __name__ == "__main__":
    run_polling()

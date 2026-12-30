"""夜盤盤前快報

早上排程（台灣 08:00，夜盤 05:00 收完、開盤 09:00 前）讀昨晚台指期夜盤
+ 昨日選股訊號，推播今日開盤方向預判與個股順風/逆風對照。

執行: uv run python premarket.py
"""

import os
import sys
from datetime import datetime

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from stock_strategies.night_session import get_night_session
from stock_strategies.sheet import read_latest_signals
from stock_strategies.notify import send_telegram, format_premarket


REQUIRED_ENV = [
    "FINMIND_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GOOGLE_SHEET_ID",
    "GOOGLE_CREDS_JSON",
]


def main():
    missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
    if missing:
        print(f"❌ 缺少環境變數: {missing}", file=sys.stderr)
        sys.exit(1)

    # fork 自訂：休市日只發一則通知
    from stock_strategies.trading_calendar import should_skip
    if should_skip():
        print("📅 今天台股休市")
        send_telegram("📅 今天台股休市，暫停盤前快報與選股")
        return

    # 1. 取得台指期夜盤
    print(f"[{datetime.now()}] 取得台指期夜盤...")
    night = get_night_session()
    if night:
        print(f"  → {night['date']} 夜盤 {night['pct']:+.2f}% ({night['label']})")
    else:
        print("  → 夜盤資料暫時取不到")

    # 2. 讀昨日訊號（沿用 14:30 排程寫進 Signals 分頁的結果）
    #    讀 300 筆以涵蓋多日（單日掃描可能就數十筆 SKIP），
    #    format_premarket 會自動挑「最近一批有 BUY/WATCH」的日期。
    print("讀取昨日訊號...")
    try:
        signals = read_latest_signals(limit=300)
    except Exception as e:
        print(f"⚠️ 讀取訊號失敗: {e}", file=sys.stderr)
        signals = []
    print(f"  → {len(signals)} 筆")

    # 3. 發送 Telegram 盤前快報
    print("發送 Telegram 盤前快報...")
    digest = os.environ.get("TG_DIGEST") == "1"       # fork 自訂：Mac 上不逐檔列，只寫 BUY 名單
    text = format_premarket(night, [] if digest else signals)
    if digest:
        days = [str(s["date"]) for s in signals]
        names = [s["name"].replace("*", "").replace("_", "") for s in signals if days and str(s["date"]) == max(days) and str(s["action"]).upper() == "BUY"]
        old = "📋 昨日無 BUY/WATCH 訊號（或尚未跑過選股）"
        assert old in text
        text = text.replace(old, f"📋 上次選股 BUY {len(names)} 檔" + ("：" + "、".join(names) if names else "") if signals else "📋 讀不到選股結果")
    # fork 自訂：外資台指期淨未平倉＋昨日 BUY/WATCH 的法人買賣超（只顯示）
    from stock_strategies.chips_view import add_premarket_chips
    text = add_premarket_chips(text)
    # fork 自訂：昨晚美股摘要（只顯示）
    from stock_strategies.us_market import us_block
    us = us_block()
    if us:
        text = text.replace("\n\n📋", f"\n\n{us}\n\n📋", 1)
    # fork 自訂：市場情緒（VIX、P/C ratio、融資、法人合計，只顯示）
    from stock_strategies.sentiment import sentiment_block
    senti = sentiment_block()
    if senti:
        text = text.replace("\n\n📋", f"\n\n{senti}\n\n📋", 1)
    # fork 自訂：全部列出後可能超過 Telegram 單則上限，自動拆成多則
    from stock_strategies.notify_sector import _split
    for part in _split(text):
        send_telegram(part)
    print("✅ 完成")


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__)
    main()

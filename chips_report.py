"""今日整理（本 fork 自訂；2026-12-30 起取代盤後籌碼）

週一到週五 17:00 由 mac/run.zsh chips 執行；也可手動：uv run python chips_report.py
內容：大盤、外資台指期、持股當日漲跌和法人、新的留意、接近提醒價、BUY 名單變動（stock_strategies/digest.py）。只顯示，不影響分數。
FinMind 實測：期貨法人約 15:00、個股法人約 16:10～16:20 更新；還沒更新就每 5 分鐘等，最多 2 小時。
"""

import sys
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from stock_strategies import deep, digest, ledger
from stock_strategies.chips_view import futures_line, futures_oi, stock_chips
from stock_strategies.dashboard import gather
from stock_strategies.notify import send_telegram
from stock_strategies.price_alert import DIR, load
from stock_strategies.sheet import read_latest_signals
from stock_strategies.trading_calendar import should_skip, taipei_today

STATE = DIR / "digest_state.json"


def wait_for_today_chips(max_minutes: int = 120, every_minutes: int = 5) -> bool:
    today = taipei_today().isoformat()
    for i in range(max_minutes // every_minutes + 1):
        c = stock_chips("2330")
        if c and c["date"] == today:
            return True
        if i == 0:
            print(f"  → 今日法人資料還沒更新，每 {every_minutes} 分鐘檢查一次")
        time.sleep(every_minutes * 60)
    return False


def main():
    if should_skip():
        print("📅 今天台股休市，不發今日整理")
        return 0
    today = taipei_today()
    if not wait_for_today_chips():
        print("⚠️ 等不到今日法人資料，用現有資料發送，訊息裡會寫日期", file=sys.stderr)
    _, closes, data = gather()
    if data["missing"]:
        print("⚠️ 抓不到價格：" + "、".join(data["missing"]))
    items = deep.collect(data["positions"])["items"]
    state = load(STATE, {})
    new, now = digest.warnings(items, state.get("warn", []))
    # 這次抓不到資料的股票，沿用上次的紀錄，免得下次又當成新的
    kept = [k for k in state.get("warn", []) if items.get(k.split("|")[0], {}).get("failed")]
    picks = digest.buys(read_latest_signals(limit=300), today)
    send_telegram(digest.build(today, data, closes, items, futures_line(futures_oi()), picks, new))
    ledger.write(STATE, {"warn": sorted({*now, *kept})})
    print("✅ 今日整理已發送")
    return 1 if data["missing"] else 0


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__)
    sys.exit(main())

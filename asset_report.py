"""每日／每週／每月資產變化 → Telegram（本 fork 自訂，只通知）

uv run python asset_report.py daily|weekly|monthly [--dry-run]
沒有新的收盤價就不發；--dry-run 只印出，不發送、不記錄。
"""

import sys
from datetime import date

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies.asset_report import (  # noqa: E402
    REPORT_FILE, baseline, format_report, has_new_close, save_report, snapshot,
)
from stock_strategies.dashboard import gather  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.price_alert import load  # noqa: E402
from stock_strategies.trading_calendar import taipei_today  # noqa: E402


def main() -> int:
    kind = sys.argv[1] if len(sys.argv) > 1 else ""
    if kind not in ("daily", "weekly", "monthly"):
        print("用法: asset_report.py daily|weekly|monthly [--dry-run]")
        return 2
    today: date = taipei_today()
    holdings, closes, data = gather()
    if data["missing"]:
        print("⚠️ 抓不到價格，總額不完整，這次不發：" + "、".join(data["missing"]))
        return 1
    state = load(REPORT_FILE, {})
    last = state.get(kind)
    if not has_new_close(last, data):
        print("沒有新的收盤價，不發")
        return 0
    text = format_report(kind, holdings, closes, data, last or baseline(kind, holdings, closes, data, today), today)
    if "--dry-run" in sys.argv:
        print(text)
        return 0
    send_telegram(text)
    save_report({**state, kind: snapshot(holdings, data)})
    print("✅ 資產通知已發送")          # 不把金額寫進紀錄檔
    return 0


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__, "daily", "weekly", "monthly", "--dry-run")
    sys.exit(main())

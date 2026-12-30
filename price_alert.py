"""每天 17:30：檢查持股提醒價位與轉帳提醒，有碰到才發 Telegram（本 fork 自訂，不下單）

uv run python price_alert.py            # 檢查，有碰到才發
uv run python price_alert.py --dry-run  # 只印出每條規則現況，不發送、不改狀態
"""

import sys

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies.dashboard import INDEX, fetch_prices  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.price_alert import (  # noqa: E402
    CONFIG_FILE, STATE_FILE, check, level_of, load, save_state, symbols,
)
from stock_strategies.trading_calendar import taipei_today  # noqa: E402


def main() -> int:
    dry = "--dry-run" in sys.argv
    config = load(CONFIG_FILE)
    if config is None:
        print(f"沒有設定檔 {CONFIG_FILE}，不檢查")
        return 0
    # 台股用證交所收盤補正：Yahoo 有時會缺最近一天
    closes, failed = fetch_prices(list(dict.fromkeys([INDEX, *symbols(config)])))
    lines, state = check(config, load(STATE_FILE, {}), closes, taipei_today())
    if dry:
        for r in config.get("rules", []):
            cs = closes.get(r["symbol"])
            lv = level_of(r, cs) if cs else None
            if lv:
                print(f"{r['name']} {cs[-1][0]} 收 {cs[-1][1]:,.2f}｜{r['op']} {lv:,.2f}｜距離 {cs[-1][1] / lv - 1:+.1%}")
        print("會通知：", *(lines or ["（無）"]), sep="\n")
    else:
        if lines:
            send_telegram("🔔 *持股提醒*\n\n" + "\n\n".join(lines))
        save_state(state)
        print(f"✅ 檢查 {len(closes)} 檔，通知 {len(lines)} 則")
    if failed:
        print("⚠️ 抓不到股價：" + "、".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__, "--dry-run")
    sys.exit(main())

"""交易日晚上：比對 00981A、0050、00919 成分股變化，有變化才發 Telegram（本 fork 自訂，只通知）

uv run python etf_report.py            # 抓資料、比對、有變化才發、存檔
uv run python etf_report.py --dry-run  # 只印出，不發送、不存檔
同一個資料日只處理一次，所以一天跑兩次不會重發。
"""

import sys
import time
from datetime import date

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies.etf_holdings import FUNDS, diff, fetch, format_fund, last_saved, save  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.price_alert import CONFIG_FILE, load, symbols  # noqa: E402
from stock_strategies.trading_calendar import taipei_today  # noqa: E402

STALE_DAYS = 14          # 比最長的春節休市久；超過代表官網或解析可能壞了


def main() -> int:
    dry = "--dry-run" in sys.argv
    mine = {s.split(".")[0] for s in symbols(load(CONFIG_FILE, {}) or {}) if s.endswith((".TW", ".TWO"))}
    messages, pending, code = [], [], 0
    for fund in FUNDS:
        for k in range(3):
            try:
                day, rows = fetch(fund)
                break
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                if k < 2:
                    time.sleep(10)
        else:
            print(f"⚠️ {fund} 抓不到：{err}")
            code = 1
            continue
        if (taipei_today() - date.fromisoformat(day)).days > STALE_DAYS:
            print(f"⚠️ {fund} 資料停在 {day}")
            code = 1
        prev = last_saved(fund)
        if prev and day <= prev[0]:
            print(f"{fund} 資料日 {day} 已處理過")
            continue
        pending.append((fund, day, rows))
        if not prev:
            print(f"{fund} 第一次存檔 {day}（{len(rows)} 檔），下次起開始比對")
            continue
        d = diff(prev[1], rows)
        print(f"{fund} {prev[0]} → {day}：新增 {len(d['added'])}、刪除 {len(d['removed'])}、股數變動 {len(d['changed'])}")
        text = format_fund(fund, prev[0], day, d, mine)
        if text:
            messages.append(text)
    if dry:
        print("會通知：", *(messages or ["（無）"]), sep="\n")
        return code
    if messages:
        send_telegram("\n\n".join(messages))        # 發送失敗會丟例外、不存檔，下次重試
    for item in pending:
        save(*item)
    print(f"✅ 存檔 {len(pending)} 檔 ETF，通知 {len(messages)} 則")
    return code


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__, "--dry-run")
    sys.exit(main())

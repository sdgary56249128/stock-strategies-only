"""交易日晚上：持股被列注意、接近處置或處置時發 Telegram（本 fork 自訂，只通知）

uv run python flags_report.py            # 由 mac/run.zsh etf（19:30、21:30）接著執行
uv run python flags_report.py --dry-run  # 只印出，不發送、不記錄
同一檔同一件事只通知一次；追蹤清單的只在網頁顯示。
"""

import re
import sys

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies import flags, ledger  # noqa: E402
from stock_strategies.dashboard import HOLDINGS_FILE  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.price_alert import DIR, load  # noqa: E402
from stock_strategies.trading_calendar import taipei_today  # noqa: E402

STATE = DIR / "flags_state.json"
key = lambda r: "|".join(str(r[k]) for k in ("code", "kind", "day", "start", "text"))


def message(rows: list[dict]) -> str:
    clean = lambda s: re.sub(r"[*_`\[\]]", "", s)
    lines = ["🚧 *持股交易狀態*"]
    for r in rows:
        span = f"\n{r['start'][5:].replace('-', '/')}～{r['end'][5:].replace('-', '/')}，期間較難買賣" if r["start"] else ""
        lines.append(f"• *{clean(r['name'])}* {r['kind']}{span}\n{clean(r['text'])[:200]}")
    return "\n\n".join(lines)


def main() -> int:
    dry, today = "--dry-run" in sys.argv, taipei_today().isoformat()
    codes = {p["symbol"].split(".")[0] for p in (load(HOLDINGS_FILE, {}) or {}).get("positions", []) if p["currency"] == "TWD"}
    rows, seen = flags.mine(flags.fetch(), codes, today), load(STATE, [])
    new = [r for r in rows if key(r) not in seen]
    if new and dry:
        print(message(new))
    elif new:
        send_telegram(message(new))
    if not dry:
        ledger.write(STATE, seen + [key(r) for r in new])
    print(f"✅ 注意、處置檢查完成，持股 {len(rows)} 則，新的 {len(new)} 則")
    return 0


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__, "--dry-run")
    sys.exit(main())

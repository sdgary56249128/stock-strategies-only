"""三大法人買賣金額、外資買賣超前 50 名 → Telegram（本 fork 自訂，只通知）

uv run python flow_report.py amount            # 15:15 三大法人買賣金額
uv run python flow_report.py top50             # 16:15 外資買超、賣超各前 50 名
uv run python flow_report.py top50 --dry-run   # 只印出，不等、不發送、不記錄
當天還沒公布就每 5 分鐘再試，最多 2 小時；同一天只發一次。
"""

import sys
import time
from datetime import date

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies import flows, ledger  # noqa: E402
from stock_strategies.dashboard import HOLDINGS_FILE  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.oplog import note  # noqa: E402
from stock_strategies.price_alert import DIR, load  # noqa: E402
from stock_strategies.trading_calendar import should_skip, taipei_today  # noqa: E402

STATE, TRIES, WAIT = DIR / "flow_state.json", 25, 300


def amount(d: date) -> list[str] | None:
    x = flows.amounts(d)
    if not x:
        return None
    try:
        total = flows.turnover(d)
    except Exception as e:                      # 比重只是附帶的，抓不到不擋法人金額
        note("成交金額抓不到", e)
        total = None
    return [flows.format_amounts(d, x, total)]


def top50(d: date) -> list[str] | None:
    rows = flows.foreign(d)
    if not rows:
        return None
    buy, sell = flows.rank(rows)
    held = {p["symbol"].split(".")[0] for p in (load(HOLDINGS_FILE, {}) or {}).get("positions", []) if p["currency"] == "TWD"}
    return [flows.format_top(d, buy, True, held), flows.format_top(d, sell, False, held)]


JOBS = {"amount": amount, "top50": top50}


def wait_for(make, d: date, tries: int) -> list[str] | None:
    for i in range(tries):
        try:
            if out := make(d):
                return out
            reason = "還沒公布"
        except flows.Refused:
            raise
        except Exception as e:
            note("法人資料抓不到", e)
            reason = "抓不到"
        if i < tries - 1:
            print(f"  → 今天的資料{reason}，5 分鐘後再試", flush=True)
            time.sleep(WAIT)
    return None


def main() -> int:
    kind, dry = next((a for a in sys.argv[1:] if a in JOBS), ""), "--dry-run" in sys.argv
    if not kind:
        print("用法: flow_report.py amount|top50 [--dry-run]")
        return 2
    if should_skip():
        print("📅 今天台股休市，不發")
        return 0
    d = taipei_today()
    state = load(STATE, {})
    if not dry and state.get(kind, {}).get("date") == d.isoformat() and state[kind]["sent"] == state[kind]["of"]:
        print("今天已經發過，不重發")
        return 0
    messages = wait_for(JOBS[kind], d, 1 if dry else TRIES)
    if not messages:
        print("⚠️ 等不到今天的資料，這次不發")
        return 1
    if dry:
        print("\n\n".join(messages))
        return 0
    old = state.get(kind, {})
    sent = old["sent"] if old.get("date") == d.isoformat() else 0       # 第二則失敗時，重跑只補第二則
    for i, text in enumerate(messages):
        if i >= sent:
            send_telegram(text)
            ledger.write(STATE, {**state, kind: {"date": d.isoformat(), "sent": i + 1, "of": len(messages)}})
    print(f"✅ 已發送 {len(messages) - sent} 則")
    return 0


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__, "amount", "top50", "--dry-run")
    sys.exit(main())

"""週六：存集保大戶持股、發追蹤清單的大戶週報（本 fork 自訂，只顯示、不影響分數）

uv run python tdcc_report.py
"""

from dotenv import load_dotenv

load_dotenv(".env")

from stock_strategies.holders import changes, fetch_and_save, format_message, history  # noqa: E402
from stock_strategies.notify import send_telegram  # noqa: E402
from stock_strategies.sheet import read_watchlist  # noqa: E402


def main():
    d, new = fetch_and_save()
    print(f"集保資料日 {d}（{'新存檔' if new else '已存過'}）")
    if not new:
        print("這週已發過或資料還沒更新，不重發")
        return
    wl = read_watchlist()
    ids = [str(w["stock_id"]) for w in wl]
    ch = changes(history(), ids)
    if ch.empty:
        print("追蹤清單沒有集保資料")
        return
    names = {str(w["stock_id"]): w.get("name", "") for w in wl}
    cats = {str(w["stock_id"]): w.get("category") or "其他" for w in wl}
    send_telegram(format_message(ch, names, cats))
    print(f"✅ 集保大戶週報已發送（{len(ch)} 檔）")


if __name__ == "__main__":
    from stock_strategies.cli import only
    only(__doc__)
    main()

"""持股網頁的追蹤清單（本 fork 自訂，只顯示）：Google Sheet 的 Watchlist ＋ 最新一天選股訊號 ＋ 收盤價"""

from .dashboard import HOLDINGS_FILE
from .etf_info import fetch_quotes
from .price_alert import load
from .sheet import read_latest_signals, read_watchlist


def build(watch: list[dict], signals: list[dict], quotes: dict, mine: set[str]) -> dict:
    day = max((str(s["date"]) for s in signals), default=None)
    sig = {str(s["stock_id"]).zfill(4): s for s in signals if str(s["date"]) == day}

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    rows = []
    for w in watch:
        code = str(w["stock_id"]).zfill(4)
        s = sig.get(code, {})
        rows.append({"code": code, "name": w.get("name") or code, "category": w.get("category") or "其他", "mine": code in mine,
                     "action": str(s.get("action") or "").upper() or None, "score": num(s.get("signal_score")),
                     "entry": num(s.get("entry_price")), "stop": num(s.get("stop_loss_price")), "target": num(s.get("target_price")),
                     "signals": str(s.get("tech_signals") or ""), "note": str(s.get("risk_notes") or ""),
                     **quotes.get(code, {"price": None, "day_pct": None})})
    return {"date": day, "rows": rows}


def collect() -> dict:
    watch = read_watchlist()
    mine = {p["symbol"].split(".")[0] for p in (load(HOLDINGS_FILE, {}) or {}).get("positions", [])}
    return build(watch, read_latest_signals(limit=300), fetch_quotes([str(w["stock_id"]).zfill(4) for w in watch]), mine)

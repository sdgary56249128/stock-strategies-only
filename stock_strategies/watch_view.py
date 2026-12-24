"""持股網頁的追蹤清單（本 fork 自訂，只顯示）：Google Sheet 的 Watchlist ＋ 最新一天選股訊號 ＋ 收盤價

ETF、美股只有價格，不參加選股評分。
"""

from concurrent.futures import ThreadPoolExecutor

from .dashboard import HOLDINGS_FILE
from .etf_info import tw_quotes
from .oplog import note
from .price_alert import fetch_closes, load
from .sheet import clean_id, market_of, read_latest_signals, read_watchlist


def build(watch: list[dict], signals: list[dict], quotes: dict, mine: set[str]) -> dict:
    day = max((str(s["date"]) for s in signals), default=None)
    sig = {clean_id(s["stock_id"]): s for s in signals if str(s["date"]) == day}

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    rows = []
    for w in watch:
        code = clean_id(w["stock_id"])
        market = market_of(code)
        s = sig.get(code, {})
        rows.append({"code": code, "name": w.get("name") or code, "category": w.get("category") or "其他", "mine": code in mine,
                     "market": market, "symbol": code, "currency": "USD" if market == "美股" else "TWD",
                     "action": str(s.get("action") or "").upper() or None, "score": num(s.get("signal_score")),
                     "entry": num(s.get("entry_price")), "stop": num(s.get("stop_loss_price")), "target": num(s.get("target_price")),
                     "signals": str(s.get("tech_signals") or ""), "note": str(s.get("risk_notes") or ""),
                     **quotes.get(code, {"price": None, "day_pct": None})})
    return {"date": day, "rows": rows}


def us_quotes(codes: list[str]) -> dict[str, dict]:
    """美股最近一個收盤價；抓不到的不回傳"""
    def one(c):
        try:
            rows = fetch_closes(c)
            return c, {"price": rows[-1][1], "day_pct": rows[-1][1] / rows[-2][1] - 1 if len(rows) > 1 else None, "date": rows[-1][0]}
        except Exception as e:
            note(f"追蹤清單抓不到 {c}", e)
            return c, None
    with ThreadPoolExecutor(8) as ex:
        return {c: q for c, q in ex.map(one, codes) if q}


def collect() -> dict:
    watch = read_watchlist(every=True)
    codes = [w["stock_id"] for w in watch]
    us = [c for c in codes if market_of(c) == "美股"]
    quotes = {**tw_quotes([c for c in codes if c not in us]), **us_quotes(us)}
    mine = {p["symbol"].split(".")[0] for p in (load(HOLDINGS_FILE, {}) or {}).get("positions", [])}
    return build(watch, read_latest_signals(limit=300), quotes, mine)

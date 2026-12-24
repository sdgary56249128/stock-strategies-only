"""美股盤前／盤中／盤後最新價（本 fork 自訂，只顯示；淨資產與損益仍用收盤價）

資料：Yahoo chart 的 1 分鐘線（includePrePost）。這個來源沒有夜盤（美東 20:00～04:00），那段時間顯示最後的盤後價。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

from .oplog import note

TAIPEI = timezone(timedelta(hours=8))


def parse(result: dict, close: float, close_date: str) -> dict | None:
    """最後一筆成交的時段與漲跌；盤前、盤中跟前一個收盤比，盤後跟當天收盤比"""
    meta = result["meta"]
    bars = [(t, c) for t, c in zip(result.get("timestamp") or [], result["indicators"]["quote"][0].get("close") or []) if c]
    if not bars:
        return None
    t, price = bars[-1]
    local = datetime.fromtimestamp(t, timezone(timedelta(seconds=meta["gmtoffset"])))
    day, reg = local.strftime("%Y-%m-%d"), meta["currentTradingPeriod"]["regular"]
    # 用當天的開收盤時間（提早收盤也對）；時段資料不是同一天時，退回一般的 09:30～16:00
    midnight = t - (local.hour * 3600 + local.minute * 60 + local.second)
    same_day = midnight <= reg["start"] < midnight + 86400
    start, end = (reg["start"], reg["end"]) if same_day else (midnight + 34200, midnight + 57600)
    phase = "盤前" if t < start else "盤中" if t < end else "盤後"
    if phase == "盤後":
        base = meta.get("regularMarketPrice")
    else:
        base = close if close_date < day else None
    if not base:
        return None
    return {"phase": phase, "price": price, "base": base, "pct": price / base - 1,
            "at": datetime.fromtimestamp(t, TAIPEI).strftime("%m/%d %H:%M")}


def fetch(positions: list[dict]) -> dict[str, dict]:
    """{代號: 最新價}；positions 用網頁資料裡的持股（要有 symbol、price、date）"""
    want = {p["symbol"]: p for p in positions if p["currency"] == "USD" and p.get("price") is not None}

    failed = []

    def one(item):
        s, p = item
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                             params={"range": "1d", "interval": "1m", "includePrePost": "true"},
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            r.raise_for_status()
            return s, parse(r.json()["chart"]["result"][0], p["price"], p["date"])
        except Exception as e:
            note(f"美股即時價抓不到 {s}", e)
            failed.append(s)
            return s, None
    with ThreadPoolExecutor(8) as ex:
        out = {s: v for s, v in ex.map(one, want.items()) if v}
    if want and len(failed) == len(want):
        raise RuntimeError("美股即時價全部抓不到")      # 不能當成「沒有資料」
    return out

"""持股網頁的 ETF 行情與成分股報價（本 fork 自訂，只顯示）

ETF：Yahoo 兩年日線＋配息（報酬用還原價，含息）；成分股：證交所即時報價，一次查多檔。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

from . import etf_sitca
from .price_alert import fetch_closes

NAMES = {"00981A": "主動統一台股增長", "0050": "元大台灣50", "00919": "群益台灣精選高息", "00878": "國泰永續高股息"}
TAIPEI = timezone(timedelta(hours=8))


def quote(m: dict, now: datetime) -> dict | None:
    """證交所報價 → 最近收盤；盤中只給昨收、不給漲跌"""
    if not m.get("prev"):
        return None
    closed = m["day"] < now.strftime("%Y-%m-%d") or now.strftime("%H:%M") >= "13:35"
    if closed and m.get("last"):
        return {"price": m["last"], "day_pct": m["last"] / m["prev"] - 1}
    return {"price": m["prev"], "day_pct": None}


def fetch_quotes(codes: list[str]) -> dict[str, dict]:
    """不知道上市或上櫃，所以兩種都問；查無的不會回傳"""
    from .dashboard import fetch_mis
    out, now = {}, datetime.now(TAIPEI)
    for i in range(0, len(codes), 40):
        part = codes[i:i + 40]
        for c, m in fetch_mis([f"{c}.TW" for c in part] + [f"{c}.TWO" for c in part]).items():
            q = quote(m, now)
            if q:
                out[c] = q
    return out


def summarize(rows: list[tuple[str, float, float]], divs: list[tuple[str, float]], q: dict | None, today: date) -> dict:
    """rows＝(日期, 收盤, 還原價)。報酬含息；資料不夠長回 None"""
    price = q["price"] if q else rows[-1][1]
    now_adj = rows[-1][2] * price / rows[-1][1]

    def ret(ref: str):
        past = [a for d, _, a in rows if d <= ref]
        return now_adj / past[-1] - 1 if past else None
    back = lambda n: (today - timedelta(days=n)).isoformat()
    year = [v for d, v in divs if d > back(365)]
    return {"price": price, "day_pct": q["day_pct"] if q else None,      # Yahoo 常缺一天，不拿來算當日漲跌
            "returns": [["1 個月", ret(back(30))], ["3 個月", ret(back(91))],
                        ["今年", ret(f"{today.year - 1}-12-31")], ["1 年", ret(back(365))]],
            "div_last": list(divs[-1]) if divs else None, "div_count": len(year),
            "yield": sum(year) / price if year else None, "spark": [c for _, c, _ in rows[-60:]]}


def fetch_etf(code: str, q: dict | None, today: date) -> dict:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.TW",
                     params={"range": "2y", "interval": "1d", "events": "div"}, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
    r.raise_for_status()
    j = r.json()["chart"]["result"][0]
    day = lambda t: datetime.fromtimestamp(t, TAIPEI).strftime("%Y-%m-%d")
    ind = j["indicators"]
    rows = [(day(t), c, a) for t, c, a in zip(j["timestamp"], ind["quote"][0]["close"], ind["adjclose"][0]["adjclose"]) if c and a]
    divs = sorted((day(v["date"]), v["amount"]) for v in j.get("events", {}).get("dividends", {}).values())
    return summarize(rows, divs, q, today)


def add_info(funds: list[dict], pos: list[dict], today: date) -> list[dict]:
    """替 etf_view 的結果補上行情；任何一項抓不到就留空，不影響其他部分"""
    by = {f["fund"]: f for f in funds}
    out = [by.get(c, {"fund": c, "count": 0, "holdings": [], "changes": None, "active": False, "date": None}) | {"name": n}
           for c, n in NAMES.items()]
    held = {p["code"] for p in pos}
    for f in out:
        if f["fund"] == "00878" and (x := etf_sitca.holdings()):
            f |= {"date": x["date"], "count": len(x["holdings"]), "monthly": True,
                  "holdings": [{**h, "mine": h["code"] in held} for h in x["holdings"]]}
    try:
        quotes = fetch_quotes(sorted({h["code"] for f in out for h in f["holdings"]} | set(NAMES)))
    except Exception:
        quotes = {}

    def one(f):
        try:
            return fetch_etf(f["fund"], quotes.get(f["fund"]), today)
        except Exception:
            return None
    with ThreadPoolExecutor(4) as ex:
        infos = list(ex.map(one, out))
    for f, info in zip(out, infos):
        f["info"] = info
        mine = [p for p in pos if p["code"] == f["fund"] and p["price"] is not None]
        f["own"] = {k: sum(p[k] for p in mine) for k in ("shares", "value", "pnl", "cost_value")} if mine else None
        for h in f["holdings"]:
            h |= quotes.get(h["code"], {"price": None, "day_pct": None})
    return out


def stock_detail(code: str) -> dict:
    """點開成分股時才抓：半年走勢、區間漲跌、跟月線季線的距離（未含息）"""
    for suffix in (".TW", ".TWO"):
        try:
            cs = [c for _, c in fetch_closes(code + suffix)]
        except Exception:
            continue
        if len(cs) >= 2:
            ma = lambda n: cs[-1] / (sum(cs[-n:]) / n) - 1 if len(cs) >= n else None
            ret = lambda n: cs[-1] / cs[-n - 1] - 1 if len(cs) > n else None
            return {"spark": cs[-60:], "m1": ret(21), "m3": ret(63), "ma20": ma(20), "ma60": ma(60),
                    "high": cs[-1] / max(cs) - 1}
    raise RuntimeError("抓不到走勢")

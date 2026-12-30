"""持股網頁的 ETF 行情與成分股報價（本 fork 自訂，只顯示）

ETF：Yahoo 兩年日線＋配息（報酬用還原價，含息）；成分股：證交所即時報價，一次查多檔。
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

from . import etf_sitca
from .oplog import note
from .price_alert import fetch_closes

NAMES = {"00981A": "主動統一台股增長", "0050": "元大台灣50", "00919": "群益台灣精選高息", "00878": "國泰永續高股息"}
TAIPEI = timezone(timedelta(hours=8))


def quote(m: dict, now: datetime) -> dict | None:
    """證交所報價 → 最近收盤；盤中只有昨收，漲跌由 fetch_quotes 補"""
    if not m.get("prev"):
        return None
    closed = m["day"] < now.strftime("%Y-%m-%d") or now.strftime("%H:%M") >= "13:35"
    if closed and m.get("last"):
        return {"price": m["last"], "day_pct": m["last"] / m["prev"] - 1, "date": m["day"]}
    return {"price": m["prev"], "day_pct": None}


def fetch_quotes(codes: list[str]) -> dict[str, dict]:
    """不知道上市或上櫃，所以兩種都問；查無的不會回傳"""
    from .dashboard import fetch_mis, official, trading_day_before
    out, now = {}, datetime.now(TAIPEI)
    for i in range(0, len(codes), 40):
        part = codes[i:i + 40]
        for c, m in fetch_mis([f"{c}.TW" for c in part] + [f"{c}.TWO" for c in part]).items():
            q = quote(m, now)
            if q:
                out[c] = q
    # 盤中只有昨收：漲跌用官方收盤算前一個交易日的，不留空
    open_now = [c for c, q in out.items() if q["day_pct"] is None]
    if open_now:
        day = trading_day_before(now.date())
        last, prev = official(day), official(trading_day_before(date.fromisoformat(day)))
        for c in open_now:
            if c in last and c in prev:
                out[c] = {"price": last[c]["close"], "day_pct": last[c]["close"] / prev[c]["close"] - 1, "date": day}
    return out


def tw_quotes(codes: list[str]) -> dict[str, dict]:
    """最近收盤；date＝價格是哪一天的。盤中用前一個交易日的官方收盤，收盤後才查即時報價，抓不到再用官方收盤"""
    from .dashboard import official, retry, trading_day_before
    now = datetime.now(TAIPEI)
    after = now.strftime("%H:%M") >= "13:35"
    got = dict(retry(lambda: fetch_quotes(codes), {})) if after else {}
    day = trading_day_before(now.date() + timedelta(days=1 if after else 0))
    for _ in range(2 if after else 1):          # 當天的收盤表下午才公布，還沒有就用前一天的
        if len(got) >= len(codes):
            break
        before = trading_day_before(date.fromisoformat(day))
        table, old = official(day), official(before)
        for c in codes:
            if c not in got and c in table:
                got[c] = {"price": table[c]["close"], "day_pct": table[c]["close"] / old[c]["close"] - 1 if c in old else None, "date": day}
        day = before
    if not got and not after:
        got = retry(lambda: fetch_quotes(codes), {})
    return got


def summarize(rows: list[tuple[str, float, float]], divs: list[tuple[str, float]], q: dict | None, today: date) -> dict:
    """rows＝(日期, 收盤, 還原價)。報酬含息；資料不夠長回 None"""
    price = q["price"] if q else rows[-1][1]
    now_adj = rows[-1][2] * price / rows[-1][1]

    def ret(ref: str):
        past = [a for d, _, a in rows if d <= ref]
        return now_adj / past[-1] - 1 if past else None
    back = lambda n: (today - timedelta(days=n)).isoformat()
    year = [v for d, v in divs if d > back(365)]
    return {"price": price, "date": q.get("date") if q else rows[-1][0], "day_pct": q["day_pct"] if q else None,      # Yahoo 常缺一天，不拿來算當日漲跌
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
    quotes = tw_quotes(sorted({h["code"] for f in out for h in f["holdings"]} | set(NAMES)))

    def one(f):
        try:
            return fetch_etf(f["fund"], quotes.get(f["fund"]), today)
        except Exception as e:
            note(f"ETF 資料抓不到 {f['fund']}", e)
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
    for suffix in (".TW", ".TWO") if code[0].isdigit() else ("",):
        try:
            rows = fetch_closes(code + suffix)
            cs = [c for _, c in rows]
        except Exception:                # 上市查不到就換上櫃；兩邊都沒有時下面會丟出錯誤
            continue
        if len(cs) >= 2:
            ma = lambda n: cs[-1] / (sum(cs[-n:]) / n) - 1 if len(cs) >= n else None
            ret = lambda n: cs[-1] / cs[-n - 1] - 1 if len(cs) > n else None
            return {"spark": cs[-60:], "date": rows[-1][0], "m1": ret(21), "m3": ret(63), "ma20": ma(20), "ma60": ma(60),
                    "high": cs[-1] / max(cs) - 1}
    raise RuntimeError("抓不到走勢")

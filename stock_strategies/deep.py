"""個股的籌碼和基本面（本 fork 自訂，只顯示、不影響選股評分）

三大法人、融資融券、本益比、月營收：FinMind；大戶持股：data/tdcc 每週存檔。
重點（notes）是固定規則算出來的，不是預測，門檻也還沒有回測；warn＝要留意的。
公布時間：法人約 16:20，融資融券約 21:00 以後，所以每一塊都各自帶日期。
"""

import os
import time
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import requests

from . import holders
from .chips_view import FINMIND_URL
from .oplog import note

SETS = {"inst": ("TaiwanStockInstitutionalInvestorsBuySell", 45, "三大法人"), "margin": ("TaiwanStockMarginPurchaseShortSale", 45, "融資融券"),
        "value": ("TaiwanStockPER", 1100, "本益比"), "revenue": ("TaiwanStockMonthRevenue", 830, "月營收")}
WHO = (("foreign", "Foreign"), ("trust", "Investment_Trust"), ("dealer", "Dealer"))
STREAK, MOVE, BIG, GROW, DROP = 5, .03, .5, .2, -.1      # 重點的門檻

_cache: dict[tuple, tuple[float, list]] = {}
_stop = {"until": 0.0}


class Paused(Exception):
    """FinMind 拒絕或額度用完，這段時間不再查"""


def clock() -> datetime:
    return datetime.now(ZoneInfo("Asia/Taipei"))


def fetch(kind: str, code: str) -> list[dict]:
    if time.time() < _stop["until"]:
        raise Paused
    name, days, _ = SETS[kind]
    now = clock()
    r = requests.get(FINMIND_URL, timeout=20, headers={"Authorization": f"Bearer {os.environ.get('FINMIND_TOKEN', '')}"},
                     params={"dataset": name, "data_id": code, "start_date": (now.date() - timedelta(days=days)).isoformat()})
    if r.status_code == 402:                          # 每小時額度用完
        _stop["until"] = time.time() + 3600
        raise Paused
    if r.status_code in (401, 403, 429):              # 被拒絕：當天不再試
        _stop["until"] = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()
        raise Paused
    r.raise_for_status()
    return r.json()["data"]


def rows_of(kind: str, code: str) -> list[dict]:
    """有快取就用；下午四點後當天資料還沒出來時半小時查一次，其餘六小時。抓不到就沿用舊的，沒有舊的才丟例外"""
    now, hit = clock(), _cache.get((kind, code))
    if hit:
        last = max((r["date"] for r in hit[1]), default="")
        waiting = kind != "revenue" and now.hour >= 16 and now.weekday() < 5 and last < now.date().isoformat()
        if time.time() - hit[0] < (1800 if waiting else 21600):
            return hit[1]
    try:
        rows = fetch(kind, code)
    except Exception as e:
        if not isinstance(e, Paused):
            note(f"{SETS[kind][2]}抓不到", e)
        if hit:
            return hit[1]
        raise
    _cache[(kind, code)] = (time.time(), rows)
    return rows


def streak(v: list[float]) -> int:
    """最近連續幾天同方向：正＝買超，負＝賣超"""
    sign = (v[-1] > 0) - (v[-1] < 0) if v else 0
    n = 0
    for x in reversed(v):
        if not sign or x * sign <= 0:
            break
        n += 1
    return n * sign


def institutional(rows: list[dict]) -> dict | None:
    """單位：張"""
    days: dict[str, dict] = {}
    for r in rows:
        who = next((k for k, p in WHO if str(r["name"]).startswith(p)), None)
        if who:
            d = days.setdefault(r["date"], dict.fromkeys(("foreign", "trust", "dealer"), 0.0))
            d[who] += ((r["buy"] or 0) - (r["sell"] or 0)) / 1000
    if not days:
        return None
    dates = sorted(days)[-20:]
    out = {"date": dates[-1], "daily": [[d, round(sum(days[d].values()))] for d in dates]}
    for k, _ in WHO:
        v = [days[d][k] for d in dates]
        out[k] = {"day": round(v[-1]), "d5": round(sum(v[-5:])), "d20": round(sum(v)), "streak": streak(v)}
        out[k]["run"] = round(sum(v[-abs(out[k]["streak"]):])) if out[k]["streak"] else 0
    return out | {"total": {n: sum(out[k][n] for k, _ in WHO) for n in ("day", "d5", "d20")}, "days": len(dates)}


def credit(rows: list[dict]) -> dict | None:
    rows = sorted(rows, key=lambda r: r["date"])
    if not rows:
        return None
    bal, short = [r["MarginPurchaseTodayBalance"] for r in rows], rows[-1]["ShortSaleTodayBalance"]
    old = bal[-6] if len(bal) > 5 else None
    return {"date": rows[-1]["date"], "balance": bal[-1], "d5": None if old is None else bal[-1] - old,
            "d5_pct": bal[-1] / old - 1 if old else None, "short": short, "ratio": short / bal[-1] if bal[-1] else None}


def valuation(rows: list[dict]) -> dict | None:
    """rank＝現在的本益比在近三年排第幾 %（100＝最貴）；虧損沒有本益比"""
    rows = sorted(rows, key=lambda r: r["date"])
    if not rows:
        return None
    x, past = rows[-1], sorted(r["PER"] for r in rows if (r["PER"] or 0) > 0)
    per = x["PER"] if (x["PER"] or 0) > 0 else None
    return {"date": x["date"], "per": per, "pbr": x["PBR"] or None, "yield": x["dividend_yield"],
            "rank": bisect_right(past, per) / len(past) if per and len(past) >= 240 else None}


def revenue(rows: list[dict]) -> dict | None:
    by = {(r["revenue_year"], r["revenue_month"]): r["revenue"] for r in rows if r["revenue"]}
    if not by:
        return None
    y, m = max(by)
    back = lambda n: ((y * 12 + m - 1 - n) // 12, (y * 12 + m - 1 - n) % 12 + 1)
    grow = lambda ks: sum(by[k] for k in ks) / sum(by[(k[0] - 1, k[1])] for k in ks) - 1 if all(k in by and (k[0] - 1, k[1]) in by for k in ks) else None
    year = [by.get(back(n)) for n in range(11, -1, -1)]
    return {"month": f"{y}-{m:02d}", "value": by[(y, m)], "yoy": grow([(y, m)]), "yoy3": grow([back(n) for n in range(3)]),
            "high": None not in year and by[(y, m)] >= max(year), "bars": [[f"{back(11 - i)[0]}-{back(11 - i)[1]:02d}", v] for i, v in enumerate(year)]}


@lru_cache(maxsize=1)
def _weeks(files: tuple) -> dict[str, list[dict]]:
    h = holders.history().sort_values("date")
    out: dict[str, list] = {}
    for r in h[["stock_id", "date", "big400_pct", "big1000_pct", "holders"]].itertuples(index=False):
        out.setdefault(r.stock_id, []).append({"date": r.date, "big400": float(r.big400_pct), "big1000": float(r.big1000_pct), "holders": int(r.holders)})
    return out


def big_holders(code: str) -> dict | None:
    files = tuple(sorted(p.name for p in holders.DIR.glob("*.parquet")))
    w = _weeks(files).get(code) if files else None
    if not w:
        return None
    diff = lambda a, k: round(w[-1][k] - a[k], 2)
    return {**w[-1], "weeks": len(w), "from": w[0]["date"], "week": diff(w[-2], "big1000") if len(w) > 1 else None,
            "since": diff(w[0], "big1000"), "people": diff(w[-2], "holders") if len(w) > 1 else None}


def until(closes: list[float], day: str | None, end: str) -> list[float]:
    """去掉 end 之後的收盤價：股價下午就有，融資晚上才有，兩邊要比同一段日子"""
    from .dashboard import trading_day_before
    n = 0
    while day and day > end and n < 10:
        day, n = trading_day_before(date.fromisoformat(day)), n + 1
    return closes[:len(closes) - n]


def notes(x: dict, closes: list[float], day: str | None = None, etf: bool = False) -> list[dict]:
    """把數字翻成幾句話；只描述現況，不說買賣。ETF 的進出多半是發行和避險，不下結論"""
    out = []
    if etf:
        return out
    add = lambda key, text, warn=False: out.append({"key": key, "text": text, "warn": warn})
    i, c, h, r, v = (x[k] for k in ("inst", "margin", "holders", "revenue", "value"))
    if i:
        for k, name in (("foreign", "外資"), ("trust", "投信")):
            if abs(i[k]["streak"]) >= STREAK:
                add(k, f"{name}連{'買' if i[k]['streak'] > 0 else '賣'} {abs(i[k]['streak'])} 天，共 {abs(i[k]['run']):,} 張", i[k]["streak"] < 0)
        f, t = i["foreign"]["d5"], i["trust"]["d5"]
        if f * t < 0 and min(abs(f), abs(t)) >= .2 * max(abs(f), abs(t)):
            add("split", f"近 5 日外資{'買' if f > 0 else '賣'}、投信{'買' if t > 0 else '賣'}，看法不同")
    closes = until(closes, day, c["date"]) if c else closes
    if c and c["d5_pct"] is not None and len(closes) > 5:
        p = closes[-1] / closes[-6] - 1
        if p <= -MOVE and c["d5_pct"] >= MOVE:
            add("margin", f"近 5 日股價跌 {-p:.1%}，融資卻增加 {c['d5_pct']:.1%}：有人借錢往下接，再跌容易有賣壓", True)
        elif p >= MOVE and c["d5_pct"] <= -MOVE:
            add("margin", f"近 5 日股價漲 {p:.1%}，融資減少 {-c['d5_pct']:.1%}：不是靠借錢追高")
    if h and h["weeks"] > 1 and abs(h["since"]) >= BIG:
        add("holders", f"千張大戶比例從 {h['from'][5:].replace('-', '/')} 起{'增加' if h['since'] > 0 else '減少'} {abs(h['since']):.2f} 個百分點", h["since"] < 0)
    if r:
        if r["yoy3"] is not None and (r["yoy3"] >= GROW or r["yoy3"] <= DROP):
            add("revenue", f"近 3 個月營收比去年同期{'多' if r['yoy3'] > 0 else '少'} {abs(r['yoy3']):.0%}", r["yoy3"] < 0)
        if r["high"]:
            add("high", f"{int(r['month'][5:])} 月營收是近 12 個月最高")
    if v:
        if v["per"] is None:
            add("loss", "近四季虧損，沒有本益比", True)
        elif v["rank"] is not None and (v["rank"] >= .9 or v["rank"] <= .1):
            add("value", f"本益比 {v['per']:.1f}，比自己近 3 年九成的時候{'高' if v['rank'] >= .9 else '低'}（不代表{'太貴' if v['rank'] >= .9 else '便宜'}）", v["rank"] >= .9)
    return sorted(out, key=lambda n: not n["warn"])


def view(code: str, closes: list[float], day: str | None = None) -> dict:
    """failed＝抓不到的項目；沒有資料（例如 ETF 沒有營收）是 None，兩種分開"""
    make, out, failed = {"inst": institutional, "margin": credit, "value": valuation, "revenue": revenue}, {}, []
    for k, f in make.items():
        try:
            out[k] = f(rows_of(k, code)) if not (code.startswith("00") and k in ("value", "revenue")) else None
        except Exception as e:
            if not isinstance(e, (Paused, requests.RequestException)):
                note(f"{SETS[k][2]}算不出來", e)
            out[k] = None
            failed.append(SETS[k][2])
    try:
        out["holders"] = big_holders(code)
    except Exception as e:
        note("大戶持股讀不到", e)
        out["holders"] = None
        failed.append("大戶持股")
    return out | {"failed": failed, "notes": notes(out, closes, day, code.startswith("00"))}


def collect(positions: list[dict]) -> dict:
    """所有台股持股一次算好"""
    todo = {p["code"]: (p.get("spark") or [], p.get("date")) for p in positions if p["currency"] == "TWD"}
    with ThreadPoolExecutor(4) as ex:
        items = dict(zip(todo, ex.map(lambda c: view(c, *todo[c]), todo)))
    if items and all(len(x["failed"]) >= len(SETS) for x in items.values()):
        raise RuntimeError("全部抓不到")
    return {"items": items}

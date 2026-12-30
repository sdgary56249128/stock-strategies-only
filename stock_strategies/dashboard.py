"""個人持股網頁的資料（本 fork 自訂，只顯示、不下單、不影響選股）

持股不在 repo 裡：~/.config/stock-alerts/holdings.json
{
  "updated": "2026-01-01",
  "positions": [{"account": "台股帳戶 1", "symbol": "2330.TW", "name": "台積電", "shares": 1000, "cost": 1000,
                 "currency": "TWD", "loan": 0, "group": "台股個股", "note": ""}],
  "dca": [{"name": "0050", "amount": 3000, "currency": "TWD", "days": [7, 14]}],
  "flow": 0          # 累計新投入的錢（買進加、賣出減，台幣），由 holdings_edit.py 維護
}
提醒價位沿用同資料夾的 config.json；每天的總額記在 history.json（也只留在本機）。
損益一律用最近一個「已收盤」的價格。
"""

import calendar
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests

from . import datasources, etf_holdings, etf_info, exposure, flags, ledger, market_calendar, official_close
from .oplog import note
from .price_alert import CALL, CALL_OLD, CONFIG_FILE, DIR, STATE_FILE, fetch_closes, level_of, load

HOLDINGS_FILE = DIR / "holdings.json"
HISTORY_FILE = DIR / "history.json"
FX, INDEX = "TWD=X", "^TWII"
TAIPEI = timezone(timedelta(hours=8))


# ---------- 價格 ----------

def patch_tw(rows: list, day: str, prev_close: float, last: float | None, closed: bool, prev_day: str) -> list:
    """Yahoo 有時缺最近一天的台股收盤，用證交所的昨收／收盤補上"""
    d = dict(rows)
    if prev_day:
        d[prev_day] = prev_close
    if closed and last:
        d[day] = last
    return sorted(d.items())


def fetch_mis(symbols: list[str]) -> dict[str, dict]:
    code = lambda s: "t00" if s == INDEX else s.split(".")[0]
    ch = "|".join(("otc_" if s.endswith(".TWO") else "tse_") + code(s) + ".tw" for s in symbols)
    r = requests.get("https://mis.twse.com.tw/stock/api/getStockInfo.jsp", params={"json": 1, "delay": 0, "ex_ch": ch},
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()

    def num(v):
        try:
            return float(v) or None
        except (TypeError, ValueError):
            return None
    return {m["c"]: {"day": f"{m['d'][:4]}-{m['d'][4:6]}-{m['d'][6:]}", "prev": num(m.get("y")), "last": num(m.get("z"))}
            for m in r.json().get("msgArray", []) if m.get("c") and m.get("d")}


def index_rows(today: date) -> list[tuple[str, float]]:
    """證交所加權指數每日收盤（這個月；月初不到兩天時加上個月）；日期也就是實際的交易日"""
    def month(d):
        r = requests.get("https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK", headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
                         params={"date": f"{d:%Y%m}01", "response": "json"})
        r.raise_for_status()
        out = []
        for x in r.json().get("data") or []:
            y, m, day = x[0].split("/")
            out.append((f"{int(y) + 1911}-{m}-{day}", float(x[4].replace(",", ""))))
        return out
    rows = month(today)
    return rows if len(rows) > 1 else month(today.replace(day=1) - timedelta(days=1)) + rows


def trading_day_before(d: date) -> str:
    tw, _ = market_calendar.closed_days(json.loads(market_calendar.FILE.read_text(encoding="utf-8")))
    return market_calendar.shift(d - timedelta(days=1), tw, -1).isoformat()


_official: dict[str, dict] = {}


def official(day: str) -> dict[str, dict]:
    """某一天全部股票的官方收盤；抓到才記住，抓不到下次再試"""
    if day not in _official:
        try:
            twse, tpex = (f(date.fromisoformat(day)) for f in (official_close._twse, official_close._tpex))
        except Exception as e:
            note(f"抓不到 {day} 官方收盤", e)
            return {}
        if not twse or not tpex:
            return {}
        _official[day] = twse | tpex
    return _official[day]


RETRY_WAITS = (5, 20)          # 連續快速重試通常一起失敗，所以隔開


def retry(fn, default):
    error, times = None, len(RETRY_WAITS) + 1
    for wait in (0, *RETRY_WAITS):
        time.sleep(wait)
        try:
            return fn()
        except Exception as e:
            error = e
    note(f"試了 {times} 次都失敗", error)
    return default


def fetch_prices(symbols: list[str]) -> tuple[dict[str, list], list[str]]:
    """{代號: [(日期, 收盤)]} 與抓不到、或補不到最近一個收盤的代號

    Yahoo 的台股日線常缺最近幾天：加權指數用證交所每日收盤，個股先用即時報價的昨收／收盤，再用每日收盤表補其餘缺的日子。
    """
    def one(s):
        error = None
        for _ in range(2):
            try:
                rows = fetch_closes(s)
                if rows:
                    return s, rows
            except Exception as e:
                error = e
        if error:
            note(f"Yahoo 抓不到 {s}", error)
        return s, None
    with ThreadPoolExecutor(8) as ex:
        got = dict(ex.map(one, symbols))
    closes = {s: r for s, r in got.items() if r}
    tw = [s for s in closes if s == INDEX or s.endswith((".TW", ".TWO"))]
    if not tw:
        return closes, [s for s in symbols if s not in closes]
    now = datetime.now(TAIPEI)
    after = now.strftime("%H:%M") >= "13:35"
    idx = retry(lambda: index_rows(now.date()), [])
    if INDEX in closes and idx:
        closes[INDEX] = sorted({**dict(closes[INDEX]), **dict(idx)}.items())
    before = trading_day_before(now.date())
    if not after:       # 盤中不顯示即時價，只需要前一個收盤：先用官方收盤表，齊了就不必查常逾時的即時報價
        table = official(before)
        for s in tw:
            if s != INDEX and (q := table.get(s.split(".")[0])):
                closes[s] = sorted({**dict(closes[s]), before: q["close"]}.items())
    need = after or any(before not in dict(closes[s]) for s in tw)
    mis = retry(lambda: fetch_mis(tw), {}) if need else {}
    days, done = [d for d, _ in idx], set()
    for s in tw:
        m = mis.get("t00" if s == INDEX else s.split(".")[0])
        if not m or not m["prev"]:
            continue
        prev_day = max((d for d in days if d < m["day"]), default="") or trading_day_before(date.fromisoformat(m["day"]))
        # 除權息日的「昨收」是參考價，不是真的收盤；跟 Yahoo 不同或 Yahoo 缺這天時，以官方收盤為準
        have = dict(closes[s]).get(prev_day)
        if s != INDEX and (have is None or abs(m["prev"] / have - 1) > 0.001) and (q := official(prev_day).get(s.split(".")[0])):
            m["prev"] = q["close"]
        closed = m["day"] < now.strftime("%Y-%m-%d") or after
        closes[s] = patch_tw(closes[s], m["day"], m["prev"], m["last"], closed, prev_day)
        done.add(s)
    # 最近一個收盤日：即時報價抓不到時照行事曆推算
    latest = max([*days, *(closes[s][-1][0] for s in done)], default="") if done else (
        trading_day_before(now.date() + timedelta(days=1 if after else 0)))
    stale = []
    for s in tw:
        have = dict(closes[s])
        if s != INDEX:
            for d in sorted({*days, latest}):
                if d not in have and d > closes[s][0][0] and (q := official(d).get(s.split(".")[0])):
                    have[d] = q["close"]
            closes[s] = sorted(have.items())
        if s not in done and closes[s][-1][0] < latest:
            stale.append(s)
    return closes, [s for s in symbols if s not in closes or s in stale]


# ---------- 計算 ----------

def _rate(p: dict, fx: float) -> float:
    return fx if p["currency"] == "USD" else 1.0


def kind(p: dict) -> str:
    """台股個股／台股ETF／美股個股／美股ETF；台股ETF 代號都是 00 開頭，美股看定期定額或 "etf": true"""
    if p["currency"] == "TWD":
        return "台股ETF" if p["symbol"].startswith("00") else "台股個股"
    return "美股ETF" if p.get("etf", p.get("group") == "定期定額") else "美股個股"


def positions(holdings: dict, closes: dict, fx: float) -> list[dict]:
    out = []
    for p in holdings["positions"]:
        cs = closes.get(p["symbol"])
        r = _rate(p, fx)
        cost = p["shares"] * p["cost"] * r
        row = {**p, "code": p["symbol"].split(".")[0], "kind": kind(p), "cost_value": cost, "price": None}
        if cs:
            value = p["shares"] * cs[-1][1] * r
            prev = cs[-2][1] if len(cs) > 1 else cs[-1][1]
            row |= {"price": cs[-1][1], "date": cs[-1][0], "value": value, "pnl": value - cost,
                    "pnl_pct": value / cost - 1 if cost else None, "day_pct": cs[-1][1] / prev - 1,
                    "day_value": p["shares"] * (cs[-1][1] - prev) * r, "spark": [c for _, c in cs[-60:]]}
        out.append(row)
    return out


def backcast(holdings: dict, closes: dict, days: int = 125) -> list[list]:
    """假設持股與融資都跟現在一樣，回推每天淨資產；任一檔還沒有價格的日子略過"""
    syms = {p["symbol"] for p in holdings["positions"]}
    if INDEX not in closes or FX not in closes or not syms <= closes.keys():
        return []
    loan = sum(p.get("loan", 0) for p in holdings["positions"])
    idx, cur, out = dict.fromkeys(syms | {FX}, 0), {}, []
    for d, _ in closes[INDEX]:
        for s in idx:
            while idx[s] < len(closes[s]) and closes[s][idx[s]][0] <= d:
                cur[s] = closes[s][idx[s]][1]
                idx[s] += 1
        if len(cur) == len(idx):
            out.append([d, sum(p["shares"] * cur[p["symbol"]] * _rate(p, cur[FX]) for p in holdings["positions"]) - loan])
    return out[-days:]


def rules_view(config: dict, closes: dict) -> list[dict]:
    out = []
    for r in config.get("rules", []):
        cs = closes.get(r["symbol"])
        lv = level_of(r, cs) if cs else None
        if not lv:
            continue
        price = cs[-1][1]
        out.append({"name": r["name"], "op": r["op"], "level": lv, "price": price, "text": r["text"],
                    "ma": {"ma20": "月線", "ma60": "季線"}.get(r["level"], ""),
                    "hit": price < lv if r["op"] == "below" else price >= lv, "gap": lv / price - 1})
    return sorted(out, key=lambda x: (not x["hit"], abs(x["gap"])))


def alert_gaps(holdings: dict, config: dict) -> dict:
    """個股持有但沒設提醒價、已賣光但提醒還在；ETF 是長期扣款或看大盤，不檢查"""
    held = {p["symbol"]: p["name"] for p in holdings["positions"]}
    ruled = {r["symbol"]: r["name"] for r in config.get("rules", [])}
    return {"no_rule": list(dict.fromkeys(p["name"] for p in holdings["positions"]
                                          if p["symbol"] not in ruled and kind(p).endswith("個股"))),
            "stale": [n for s, n in ruled.items() if s not in held and not s.startswith("^")]}


def _on(year: int, month: int, day: int) -> date | None:
    return date(year, month, day) if day <= calendar.monthrange(year, month)[1] else None


def upcoming(holdings: dict, config: dict, state: dict, today: date, days: int = 21) -> list[dict]:
    end, out = today + timedelta(days=days), []
    months = [(today.year, today.month), (today.year + today.month // 12, today.month % 12 + 1)]
    for x in holdings.get("dca", []):
        unit = "US$" if x["currency"] == "USD" else "NT$"
        for y, m in months:
            for n in x["days"]:
                d = _on(y, m, n)
                if d and today <= d <= end:
                    out.append({"date": d.isoformat(), "kind": "dca", "text": f"{x['name']} 扣款 {unit}{x['amount']:,}"})
    for x in config.get("monthly", []):
        for y, m in months:
            d = _on(y, m, x["day"])
            if d and today <= d <= end and d.isoformat() >= x.get("start", ""):
                out.append({"date": d.isoformat(), "kind": "todo", "text": x["text"]})
    done = state.get("done", {})
    for x in config.get("dates", []):
        if today.isoformat() <= x["date"] and f"date|{x['date']}|{x['text']}" not in done:
            out.append({"date": x["date"], "kind": "todo", "text": x["text"]})
    return sorted(out, key=lambda x: (x["date"], x["kind"] == "dca"))


def dca_pending(holdings: dict, today: date) -> int:
    """持股更新日之後、昨天以前已經扣款的定期定額筆數（還沒加進持股）"""
    d, n = date.fromisoformat(holdings.get("updated") or today.isoformat()) + timedelta(days=1), 0
    while d < today:
        n += sum(d.day in x["days"] for x in holdings.get("dca", []))
        d += timedelta(days=1)
    return n


def movers(holdings: dict, closes: dict, fx: float, ref_tw: str, ref_us: str) -> list[dict]:
    """從參考日收盤到現在，每檔（同代號合併）的市值變化，依影響大小排序"""
    out = {}
    for p in holdings["positions"]:
        cs, ref = closes[p["symbol"]], ref_us if p["currency"] == "USD" else ref_tw
        base = next((c for d, c in reversed(cs) if d <= ref), cs[0][1])
        r = out.setdefault(p["symbol"], {"name": p["name"], "currency": p["currency"], "pct": cs[-1][1] / base - 1, "change": 0.0})
        r["change"] += p["shares"] * (cs[-1][1] - base) * _rate(p, fx)
    return sorted(out.values(), key=lambda r: -abs(r["change"]))


def etf_view(mine: set[str]) -> list[dict]:
    out = []
    for fund, name in etf_holdings.FUNDS.items():
        files = sorted((etf_holdings.DIR / fund).glob("*.csv"))
        if not files:
            continue
        rows = etf_holdings.read(files[-1])
        item = {"fund": fund, "name": name, "date": files[-1].stem, "count": len(rows), "active": fund in etf_holdings.ACTIVE,
                "holdings": [{"code": r["code"], "name": r["name"], "weight": r["weight"], "mine": r["code"] in mine}
                             for r in sorted(rows, key=lambda r: -r["weight"])], "changes": None}
        if len(files) > 1:
            d = etf_holdings.diff(etf_holdings.read(files[-2]), rows)
            pick = lambda rs: [{"code": r["code"], "name": r["name"], "weight": r["weight"], "pct": r.get("pct"),
                                "effect": r.get("effect"), "mine": r["code"] in mine} for r in rs]
            moved = [r for r in d["changed"] if abs(r["effect"]) >= etf_holdings.MIN_EFFECT] if item["active"] else []
            item["changes"] = {"from": files[-2].stem, "added": pick(d["added"]), "removed": pick(d["removed"]), "moved": pick(moved)}
        out.append(item)
    return out


def margin_view(m: dict | None, closes: dict) -> dict | None:
    """維持率、離追繳線還能跌多少、擔保股票一起跌時的維持率"""
    if not m:
        return None
    out = {"ratio": None, "warn": m["warn"], "call": CALL, "call_old": CALL_OLD}
    if all(closes.get(s) for s in m["collateral"]):
        ratio = sum(closes[s][-1][1] * n for s, n in m["collateral"].items()) / m["loan"] * 100
        out |= {"ratio": ratio, "room": [[line, max(0.0, 1 - line / ratio)] for line in (CALL_OLD, CALL)],
                "stress": [[drop, ratio * (1 - drop)] for drop in (.1, .2, .3, .4, .5)]}
    return out


def build(holdings: dict, config: dict, state: dict, closes: dict, missing: list[str], today: date) -> dict:
    if FX not in closes:
        raise RuntimeError("抓不到美元匯率")
    fx = closes[FX][-1][1]
    pos = positions(holdings, closes, fx)
    ok = [p for p in pos if p["price"] is not None]
    total = lambda k, rows=ok: sum(p[k] for p in rows)
    tw, us = [p for p in ok if p["currency"] == "TWD"], [p for p in ok if p["currency"] == "USD"]
    loan = sum(p.get("loan", 0) for p in pos)
    groups = {}
    for p in ok:
        groups[p["kind"]] = groups.get(p["kind"], 0) + p["value"]
    index = closes.get(INDEX)
    return {
        "updated": holdings.get("updated"), "dca_pending": dca_pending(holdings, today), "missing": missing, "fx": fx,
        "tw_date": max((p["date"] for p in tw), default=None), "us_date": max((p["date"] for p in us), default=None),
        "net": total("value") - loan, "gross": total("value"), "loan": loan, "pnl": total("pnl"), "cost": total("cost_value"),
        "day": total("day_value"), "day_tw": total("day_value", tw), "day_us": total("day_value", us),
        "tw": {"value": total("value", tw), "pnl": total("pnl", tw), "cost": total("cost_value", tw)},
        "us": {"value": total("value", us), "pnl": total("pnl", us), "cost": total("cost_value", us)},
        "margin": margin_view(config.get("margin"), closes),
        "index": {"price": index[-1][1], "day_pct": index[-1][1] / index[-2][1] - 1} if index and len(index) > 1 else None,
        "positions": pos, "groups": sorted(({"name": k, "value": v} for k, v in groups.items()), key=lambda g: -g["value"]),
        "rules": rules_view(config, closes), "gaps": alert_gaps(holdings, config), "upcoming": upcoming(holdings, config, state, today),
        "movers": movers(holdings, closes, fx, *(max((d for d, _ in rows[:-1]), default="") for rows in (
            closes.get(INDEX, []), next((closes[p["symbol"]] for p in us), [])))) if not missing else [],
        "backcast": backcast(holdings, closes), "etf": etf_view({p["code"] for p in pos}),
    }


def record(data: dict) -> list[list]:
    """每個台股交易日記一筆實際淨資產；有缺價就不記"""
    hist = load(HISTORY_FILE, {})
    if not data["missing"] and data["tw_date"]:
        new = round(data["net"])
        if hist.get(data["tw_date"]) != new:
            hist[data["tw_date"]] = new
            tmp = HISTORY_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(hist, indent=0), encoding="utf-8")
            os.chmod(tmp, 0o600)
            tmp.replace(HISTORY_FILE)
    return [[d, v] for d, v in sorted(hist.items())]


def gather() -> tuple[dict, dict, dict]:
    """(持股設定, 收盤價, 網頁資料)"""
    holdings = load(HOLDINGS_FILE)
    if holdings is None:
        raise RuntimeError(f"沒有持股設定檔 {HOLDINGS_FILE}")
    config, state = load(CONFIG_FILE, {}), load(STATE_FILE, {})
    symbols = list(dict.fromkeys([INDEX, FX] + [p["symbol"] for p in holdings["positions"]]
                                 + [r["symbol"] for r in config.get("rules", [])]
                                 + list(config.get("margin", {}).get("collateral", {}))))
    closes, missing = fetch_prices(symbols)
    data = build(holdings, config, state, closes, missing, datetime.now(TAIPEI).date())
    return holdings, closes, data


def collect() -> dict:
    _, _, data = gather()
    data["history"] = record(data)
    data["etf"] = etf_info.add_info(data["etf"], data["positions"], datetime.now(TAIPEI).date())
    try:
        names = {**etf_holdings.FUNDS, "2330": "台積電", **{p["code"]: p["name"] for p in data["positions"]}}
        data["days"] = market_calendar.collect(datetime.now(TAIPEI).date(), names)
    except Exception as e:
        note("讀不到行事曆", e)
        data["days"], data["days_error"] = [], True
    codes = {p["code"] for p in data["positions"] if p["currency"] == "TWD"}
    data["flags"] = flags.safe(codes, datetime.now(TAIPEI).date().isoformat())
    try:
        data["ledger"] = ledger.summary(data["net"], dict(data["history"]), load(ledger.TRADES, {}), load(ledger.DIVS, []), data["tw_date"])
        info = datasources.get_stock_info()
        industry = dict(zip(info["stock_id"], info["industry_category"].fillna(""))) if not info.empty else {}
        data["exposure"] = exposure.look_through(data["positions"], data["etf"], industry)
    except Exception as e:
        note("報酬或比重算不出來", e)
        data["extra_error"] = True
    data["fetched"] = datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M")
    return data

"""私人帳本：每日備份、股利、交易紀錄與報酬（本 fork 自訂；資料只在 ~/.config/stock-alerts/，不進 git）

backup/YYYY-MM-DD/   每天一份持股、設定、紀錄；全部保留，不自動刪
trades.json          {"trades": [買賣紀錄], "years": {"2026": {"realized": 已實現, "dividend": 股利}}}
dividends.json       [{"symbol", "name", "ex", "per", "shares", "currency", "amount"}]，amount 是台幣
股利在除息日就算進報酬（之後才會入帳）。美股現金股利先扣 30% 稅；沒有算台股的健保補充保費和所得稅。
"""

import json
import os
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from .oplog import note
from .price_alert import DIR, load

TRADES, DIVS, BACKUP, STATE = DIR / "trades.json", DIR / "dividends.json", DIR / "backup", DIR / "ledger_state.json"
KEEP = ("holdings.json", "config.json", "history.json", "state.json", "report.json", "trades.json", "dividends.json")
START = "2026-12-24"          # 從這天之後的除息日開始自動記
US_TAX = 0.30


def write(path: Path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def backup(now: datetime, before_edit: bool = False) -> Path:
    """每天留第一份；改持股之前另外留一份帶時間的"""
    to = BACKUP / f"{now:%Y-%m-%d}"
    BACKUP.mkdir(mode=0o700, parents=True, exist_ok=True)
    to.mkdir(mode=0o700, exist_ok=True)
    for name in KEEP:
        src = DIR / name
        dst = to / (f"{src.stem}-{now:%H%M%S}.json" if before_edit else name)
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
            os.chmod(dst, 0o600)
    return to


def shares_before(ex: str, holdings: dict) -> dict[str, float]:
    """除息日前一天的股數：用除息日之前最近的一份備份，沒有就用現在的"""
    days = sorted(p.name for p in BACKUP.glob("20*") if p.name < ex and (p / "holdings.json").exists())
    h = load(BACKUP / days[-1] / "holdings.json") if days else holdings
    out = {}
    for p in h["positions"]:
        out[p["symbol"]] = out.get(p["symbol"], 0) + p["shares"]
    return out


def twse_dividends(start: str, today: str) -> list[tuple[str, str, float, str]]:
    """證交所除權息計算結果 [(日期, 代號, 每股, 權/息)]"""
    r = requests.get("https://www.twse.com.tw/rwd/zh/exRight/TWT49U", headers={"User-Agent": "Mozilla/5.0"}, timeout=30,
                     params={"startDate": start.replace("-", ""), "endDate": today.replace("-", ""), "response": "json"})
    r.raise_for_status()
    out = []
    for x in r.json().get("data") or []:
        y, m, d = x[0].replace("年", "/").replace("月", "/").replace("日", "").split("/")
        out.append((f"{int(y) + 1911}-{m}-{d}", x[1].strip(), float(x[5].replace(",", "")), x[6].strip()))
    return out


def yahoo_dividends(symbol: str) -> list[tuple[str, float]]:
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}", headers={"User-Agent": "Mozilla/5.0"}, timeout=20,
                     params={"range": "3mo", "interval": "1d", "events": "div"})
    r.raise_for_status()
    x = r.json()["chart"]["result"][0]
    return [(datetime.utcfromtimestamp(int(v["date"]) + x["meta"]["gmtoffset"]).strftime("%Y-%m-%d"), float(v["amount"]))
            for v in x.get("events", {}).get("dividends", {}).values()]


def sync_dividends(holdings: dict, fx: float, today: str) -> int:
    """把已經除息的股利記下來；同一檔同一天只記一次。回傳新增筆數；抓不到會丟例外，下次再補"""
    rows, seen = load(DIVS, []), set()
    seen = {(r["symbol"], r["ex"]) for r in rows}
    names = {p["symbol"]: p["name"] for p in holdings["positions"]}
    money = {p["symbol"]: p["currency"] for p in holdings["positions"]}
    found = []
    tw = {s.split(".")[0]: s for s in names if s.endswith(".TW")}
    found += [(tw[c], ex, per, "" if kind == "息" else kind) for ex, c, per, kind in twse_dividends(START, today) if c in tw]
    for s in names:
        if not s.endswith(".TW"):
            found += [(s, ex, per, "") for ex, per in yahoo_dividends(s)]
    n = 0
    for s, ex, per, kind in found:
        if not START < ex <= today or (s, ex) in seen:
            continue
        qty = shares_before(ex, holdings).get(s, 0)
        if qty:
            rate = fx * (1 - US_TAX) if money[s] == "USD" else 1
            rows.append({"symbol": s, "name": names[s], "ex": ex, "per": per, "shares": qty, "currency": money[s],
                         "amount": 0 if kind else round(qty * per * rate, 2), **({"kind": kind} if kind else {})})
            n += 1
    if n:
        write(DIVS, sorted(rows, key=lambda r: r["ex"]))
    return n


def daily(now: datetime, holdings: dict, fx: float):
    """每天 09:00、17:00 之後各一次：備份、記股利。失敗會記錄，下次再試"""
    if now.hour < 9:
        return
    slot, st = f"{now:%Y-%m-%d} {'pm' if now.hour >= 17 else 'am'}", load(STATE, {})
    if st.get("slot") == slot:
        return
    backup(now)
    try:
        sync_dividends(holdings, fx, f"{now:%Y-%m-%d}")
    except Exception as e:
        note("股利更新失敗", e)
        return
    write(STATE, {"slot": slot})


def between(divs: list[dict], after: str, to: str, usd: bool) -> float:
    return sum(d["amount"] for d in divs if (d["currency"] == "USD") == usd and after < d["ex"] <= to)


def xirr(flows: list[tuple[date, float]]) -> float | None:
    """flows：投入為負、取回為正，最後一筆是現在的淨值"""
    f = lambda r: sum(v / (1 + r) ** ((d - flows[0][0]).days / 365) for d, v in flows)
    lo, hi = -0.99, 10.0
    if f(lo) * f(hi) > 0:
        return None
    for _ in range(100):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(lo) * f(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def summary(net: float, history: dict, trades: dict, divs: list[dict], today: str) -> dict:
    """真實報酬：從開始記錄那天到現在，扣掉新投入的錢、加上股利；滿一年才換算年化"""
    year = today[:4]
    rows = trades.get("trades", [])
    y = trades.get("years", {}).get(year, {})
    out = {"dividend_year": sum(d["amount"] for d in divs if d["ex"][:4] == year) + y.get("dividend", 0),
           "realized_year": sum(t.get("realized", 0) for t in rows if t["date"][:4] == year) + y.get("realized", 0),
           "year": year, "year_known": bool(y) or min(history, default=today) <= f"{year}-01-05",
           "recent": sorted(divs, key=lambda d: d["ex"], reverse=True)[:8],
           "trades": sorted(rows, key=lambda t: t["date"], reverse=True)[:8], "start": None}
    if not history:
        return out
    start = min(history)
    d0, d1 = date.fromisoformat(start), date.fromisoformat(today)
    span = (d1 - d0).days
    flows = [(date.fromisoformat(t["date"]), t["flow"]) for t in rows if t["date"] > start]
    got = [(date.fromisoformat(d["ex"]), d["amount"]) for d in divs if d["ex"] > start]
    gain = net - history[start] - sum(v for _, v in flows) + sum(v for _, v in got)
    base = history[start] + sum(v * ((d1 - d).days / span if span else 0) for d, v in flows)
    out |= {"start": start, "gain": gain, "gain_pct": gain / base if base > 0 else None, "days": span, "dividend": sum(v for _, v in got),
            "irr": xirr([(d0, -history[start]), *((d, -v) for d, v in flows), *got, (d1, net)]) if span >= 365 else None}
    return out

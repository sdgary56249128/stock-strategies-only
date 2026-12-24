"""重要日子：結算、指數調整、休市、美國數據、持股除息與財報（本 fork 自訂，只顯示）

固定日期在 data/market_calendar.json（每年底要換新年度，網頁快到期時會提醒）；
結算日和台灣指數調整日照規則計算，遇休市順延；除息日每 12 小時抓一次證交所、櫃買中心預告。
日期一律是台灣時間。
"""

import json
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from .oplog import note

FILE = Path(__file__).resolve().parent.parent / "data" / "market_calendar.json"
NY, TAIPEI = ZoneInfo("America/New_York"), ZoneInfo("Asia/Taipei")
_ex: dict = {"at": 0.0, "rows": []}


def closed_days(cal: dict) -> tuple[set[date], set[date]]:
    tw = set()
    for a, b, _ in cal["tw_holidays"]:
        d = date.fromisoformat(a)
        while d <= date.fromisoformat(b):
            tw.add(d)
            d += timedelta(days=1)
    return tw, {date.fromisoformat(d) for d, _ in cal["us_holidays"]}


def shift(d: date, closed: set[date], step: int) -> date:
    while d.weekday() >= 5 or d in closed:
        d += timedelta(days=step)
    return d


def nth(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def nth_trading_day(year: int, month: int, n: int, closed: set[date]) -> date:
    d = shift(date(year, month, 1), closed, 1)
    for _ in range(n - 1):
        d = shift(d + timedelta(days=1), closed, 1)
    return d


def taipei_time(day: str, hour: int, minute: int) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, minute=minute, tzinfo=NY).astimezone(TAIPEI)


def roc(s: str) -> str:
    return f"{int(s[:-4]) + 1911}-{s[-4:-2]}-{s[-2:]}"


def ex_dividends() -> list[tuple[str, str, str]]:
    """[(日期, 代號, 除息／除權)]；抓不到時沿用上次的"""
    if time.time() - _ex["at"] < 43200:
        return _ex["rows"]
    try:
        get = lambda u: requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=20).json()
        rows = [(roc(x["Date"]), x["Code"], "除" + x["Exdividend"].removeprefix("除"))
                for x in get("https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL")]
        rows += [(roc(x["ExRrightsExDividendDate"]), x["SecuritiesCompanyCode"], x["ExRrightsExDividend"])
                 for x in get("https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost")]
        _ex.update(at=time.time(), rows=rows)
    except Exception as e:
        note("除權息日期抓不到", e)
        _ex["at"] = time.time() - 43200 + 1800          # 半小時後再試
    return _ex["rows"]


def build(cal: dict, today: date, names: dict[str, str], ex: list[tuple[str, str, str]]) -> list[dict]:
    """names：{代號: 名稱}，只列這些股票的除息、財報"""
    tw, us = closed_days(cal)
    through = date.fromisoformat(cal["through"])
    out = []

    def add(d, kind, title, note="", est=False, end=None):
        d = d if isinstance(d, date) else date.fromisoformat(d)
        if today <= (end or d) and d <= through:
            out.append({"date": d.isoformat(), "end": end.isoformat() if end and end != d else None, "kind": kind, "title": title,
                        "note": note, "est": est})

    y, m = today.year, today.month
    while (y, m) <= (through.year, through.month):
        add(shift(nth(y, m, 2, 3), tw, 1), "結算", "台指期、選擇權結算", "13:30 最後交易")
        add(date(y, m, 10), "持股", "月營收公布截止", "上市櫃公司公布上個月營收")
        if m % 3 == 0:
            d = shift(nth(y, m, 4, 3), us, -1)
            add(d, "結算", "美股四巫日", "期貨、選擇權同天到期")
            add(nth(y, m, 4, 1), "調整", "台灣 50 名單公布", "0050 換股名單", est=True)
            add(shift(nth(y, m, 4, 3), tw, -1), "調整", "台灣 50 調整", "0050 換股，收盤後生效", est=True)
        if m in (5, 12):
            add(nth_trading_day(y, m, 17 if m == 5 else 7, tw), "調整", "00919 成分股審核", "之後分 8 個交易日換股", est=True)
        y, m = y + m // 12, m % 12 + 1
    for a, b, name in cal["tw_holidays"]:
        add(a, "休市", "台股休市", name, end=date.fromisoformat(b))
    for d, name in cal["us_holidays"]:
        add(d, "休市", "美股休市", name)
    for d in cal["us_early_close"]:
        add(d, "休市", "美股提早收盤", f"台灣時間隔天 {taipei_time(d, 13, 0):%H:%M} 收盤")
    for key, title, h, mi in (("fomc", "Fed 利率決議", 14, 0), ("cpi", "美國 CPI 通膨", 8, 30), ("jobs", "美國非農就業", 8, 30)):
        for d in cal[key]:
            t = taipei_time(d, h, mi)
            add(t.date(), "美國", title, f"{'凌晨 ' if t.hour < 6 else ''}{t:%H:%M} 公布")
    for announce, effective in cal["msci"]:
        fund = "，00878 也看這次" if announce[5:7] in ("05", "11") else ""
        add(date.fromisoformat(announce) + timedelta(days=1), "調整", "MSCI 名單公布", "台灣時間清晨" + fund)
        last = shift(date.fromisoformat(effective) - timedelta(days=1), tw, -1)
        add(last, "調整", "MSCI 調整", "收盤後生效，尾盤量容易放大" + ("；00878 同期換股" if fund else ""))
    seen = set()
    for d, code, what in ex:
        if code in names:
            seen.add(code)
            add(d, "持股", f"{names[code]} {what}", code)
    for d, code, title, note in cal["estimates"]:
        if code in names and not (code in seen and "除息" in title):
            add(d, "持股", title, note, est=True)
    if (through - today).days < 60:
        add(through, "調整", "行事曆資料到期", "請 Claude 換成新年度的日期")
    return sorted(out, key=lambda x: (x["date"], x["kind"]))


def collect(today: date, names: dict[str, str]) -> list[dict]:
    return build(json.loads(FILE.read_text(encoding="utf-8")), today, names, ex_dividends())

"""00878 成分股（本 fork 自訂，只顯示）：國泰投信不開放程式讀取，改用投信投顧公會的公開月報、季報

IN2629＝每月前 10 大；IN2630＝每季比重 1% 以上的全部持股。比重以月報為準，其餘用季報補上並標明日期。
"""

import calendar
import html
import json
import re
import time

import requests

from .price_alert import DIR, load

FILE = DIR / "etf_00878.json"
KEY, COMPANY = "永續高股息ETF基金", "A0037"
PAGES = {"month": "https://www.sitca.org.tw/ROC/Industry/IN2629.aspx?pid=IN22601_04",
         "quarter": "https://www.sitca.org.tw/ROC/Industry/IN2630.aspx?pid=IN22601_05"}


def parse(page: str) -> list[dict]:
    """表格每檔基金第一列多一欄基金名稱；取出目標基金的台股"""
    out, inside = [], False
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S):
        c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        i = next((k for k, x in enumerate(c) if x in ("國內上市", "國內上櫃")), None)
        if any("基金" in x and "國泰" in x for x in c[:1]):
            inside = KEY in c[0]
        if inside and i is not None and len(c) < 14 and re.fullmatch(r"\d{4,6}[A-Z]?", c[i + 1]):
            out.append({"code": c[i + 1], "name": c[i + 2], "weight": float(c[-1])})
    return out


def query(url: str) -> tuple[str, list[dict]]:
    s, h, p = requests.Session(), {"User-Agent": "Mozilla/5.0"}, "ctl00$ContentPlaceHolder1$"
    t = s.get(url, headers=h, timeout=30).text
    ym = max(re.findall(r'value="(\d{6})"', t))
    data = {m[0]: html.unescape(m[1]) for m in re.findall(r'<input type="hidden" name="([^"]+)"[^>]*?value="([^"]*)"', t)}
    data |= {p + "ddlQ_YM": ym, p + "rdo1": "rbComid", p + "ddlQ_Comid": COMPANY, p + "ddlQ_Class": "AA1",
             p + "ddlQ_Comid1": "A0001", p + "ddlQ_Class1": "", p + "BtnQuery": "查詢"}
    r = s.post(url, data=data, headers=h, timeout=60)
    r.raise_for_status()
    r.encoding = "utf-8"
    y, m = int(ym[:4]), int(ym[4:])
    return f"{y}-{m:02d}-{calendar.monthrange(y, m)[1]}", parse(r.text)


def merge(month: tuple, quarter: tuple) -> dict:
    top = {r["code"] for r in month[1]}
    rest = [{**r, "asof": quarter[0]} for r in quarter[1] if r["code"] not in top] if quarter[0] < month[0] else []
    rows = month[1] if quarter[0] < month[0] else quarter[1]
    return {"date": max(month[0], quarter[0]), "holdings": rows + rest}


def holdings() -> dict | None:
    """一天最多查一次；查不到就用上次的"""
    old = load(FILE)
    if old and time.time() - old["at"] < 86400:
        return old
    try:
        new = merge(query(PAGES["month"]), query(PAGES["quarter"]))
        if len(new["holdings"]) < 10:
            raise ValueError("資料不完整")
    except Exception:
        return old
    FILE.write_text(json.dumps({**new, "at": time.time()}, ensure_ascii=False), encoding="utf-8")
    return new

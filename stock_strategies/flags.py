"""注意股、處置股（本 fork 自訂，只顯示和通知）

證交所、櫃買中心開放資料，免費。處置期間會改成人工分盤撮合，較難買賣，也可能要先收足款項。
"""

import re
import time

import requests

from .market_calendar import roc
from .oplog import note

TWSE, TPEX = "https://openapi.twse.com.tw/v1/announcement/", "https://www.tpex.org.tw/openapi/v1/"
_cache = {"at": 0.0, "rows": []}


def period(s: str) -> tuple[str, str] | None:
    """115/12/21～115/12/28 或 1151224~1151231"""
    d = [x.replace("/", "") for x in re.split("[～~]", s or "")]
    return (roc(d[0]), roc(d[1])) if len(d) == 2 and all(x.isdigit() for x in d) else None


def parse(punish: list, notice: list, near: list, otc_punish: list, otc_notice: list) -> list[dict]:
    """[{code, name, kind, day, start, end, text}]"""
    out = []

    def add(code, name, kind, day, text, span=None):
        if code:
            out.append({"code": code.strip(), "name": name.strip(), "kind": kind, "day": day, "text": re.sub(r"\s+", " ", text or "").strip(),
                        "start": span[0] if span else None, "end": span[1] if span else None})
    for x in punish:
        m = re.search(r"約每\s*(\S{1,4}?)\s*分鐘", x["Detail"])
        add(x["Code"], x["Name"], "處置", roc(x["Date"]) if x["Date"] else None,
            x["ReasonsOfDisposition"] + (f"；約每 {m[1]} 分鐘撮合一次" if m else ""), period(x["DispositionPeriod"]))
    for x in otc_punish:
        m = re.search(r"約每\s*(\S{1,4}?)\s*分鐘", x["DisposalCondition"])
        add(x["SecuritiesCompanyCode"], x["CompanyName"], "處置", roc(x["Date"]),
            x["DispositionReasons"] + (f"；約每 {m[1]} 分鐘撮合一次" if m else ""), period(x["DispositionPeriod"]))
    for x in notice:
        add(x["Code"], x["Name"], "注意", roc(x["Date"]) if x["Date"] else None, x["TradingInfoForAttention"])
    for x in otc_notice:
        add(x["SecuritiesCompanyCode"], x["CompanyName"], "注意", roc(x["Date"]), x["TradingInformation"])
    for x in near:
        add(x["Code"], x["Name"], "接近處置", None, x["RecentlyMetAttentionSecuritiesCriteria"])
    return out


def fetch() -> list[dict]:
    """一小時內用快取；抓不到會丟例外"""
    if time.time() - _cache["at"] < 3600:
        return _cache["rows"]

    def get(u):
        r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
        return r.json()
    rows = parse(get(TWSE + "punish"), get(TWSE + "notice"), get(TWSE + "notetrans"),
                 get(TPEX + "tpex_disposal_information"), get(TPEX + "tpex_trading_warning_information"))
    _cache.update(at=time.time(), rows=rows)
    return rows


def mine(rows: list[dict], codes: set[str], today: str) -> list[dict]:
    """只留這些股票，處置已經結束的不列；處置排前面"""
    order = {"處置": 0, "接近處置": 1, "注意": 2}
    return sorted((r for r in rows if r["code"] in codes and not (r["end"] and r["end"] < today)), key=lambda r: (order[r["kind"]], r["code"]))


def safe(codes: set[str], today: str) -> dict:
    try:
        return {"items": mine(fetch(), codes, today), "error": False}
    except Exception as e:
        note("注意股、處置股抓不到", e)
        return {"items": [], "error": True}

"""三大法人買賣金額、外資買賣超前 50 名（本 fork 自訂，只通知、不影響選股評分）

來源：證交所和櫃買中心每日公布的統計。
法人成交比重＝三大法人（買進＋賣出）÷ 2 ÷ 上市總成交金額。
金額：外資自營商已算在自營商裡，所以不另外加（跟兩邊官方的合計一致）。
前 50 名：依張數排（2026-12-30 使用者選的；金額排法看起來沒有感覺）。
"""

import re
from datetime import date

import requests

from .official_close import HEADERS, _num

TOP = 50


class Refused(Exception):
    """網站拒絕：當天不再試"""


def get(url: str, params: dict) -> dict:
    r = requests.get(url, params={**params, "response": "json"}, headers=HEADERS, timeout=30)
    if r.status_code in (401, 403, 429):
        raise Refused(f"HTTP {r.status_code}")
    r.raise_for_status()
    return r.json()


def _kind(name: str) -> str | None:
    n = name.strip().replace("　", "")
    return ("foreign" if n.startswith("外資及陸資") and "不含" in n else "trust" if n == "投信"
            else "self" if n.startswith("自營商") and "自行買賣" in n else "hedge" if n.startswith("自營商") and "避險" in n
            else "total" if n in ("合計", "三大法人合計*") else None)


def _amounts(rows: list[list]) -> dict[str, float]:
    out = {k: _num(r[3]) for r in rows if (k := _kind(r[0]))}
    need = ("foreign", "trust", "self", "hedge", "total")
    if any(out.get(k) is None for k in need):
        raise ValueError("三大法人欄位跟以前不同")
    if abs(sum(out[k] for k in need[:4]) - out["total"]) > 1e6:
        raise ValueError("三大法人加起來跟官方合計不同")
    return out | {"gross": next(_num(r[1]) + _num(r[2]) for r in rows if _kind(r[0]) == "total")}


def amounts(d: date) -> dict[str, dict] | None:
    """{"上市": {...}, "上櫃": {...}}，單位元；有一邊還沒公布就回 None"""
    a = get("https://www.twse.com.tw/rwd/zh/fund/BFI82U", {"type": "day", "dayDate": f"{d:%Y%m%d}"})
    if a.get("date") != f"{d:%Y%m%d}" or not a.get("data"):
        return None
    b = get("https://www.tpex.org.tw/www/zh-tw/insti/summary", {"type": "Daily", "date": f"{d:%Y/%m/%d}"})
    if b.get("date") != f"{d:%Y%m%d}" or not b.get("tables") or not b["tables"][0].get("data"):
        return None
    return {"上市": _amounts(a["data"]), "上櫃": _amounts(b["tables"][0]["data"])}


def yi(v: float, digits: int = 1) -> str:
    v = round(v / 1e8, digits) + 0.0
    return f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):,.{digits}f}"


def turnover(d: date) -> float | None:
    """上市總成交金額（元）；還沒公布回 None"""
    j = get("https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK", {"date": f"{d:%Y%m%d}"})
    day = f"{d.year - 1911}/{d:%m/%d}"
    return next((_num(r[2]) for r in j.get("data") or [] if r[0].strip() == day), None)


def format_amounts(d: date, x: dict[str, dict], total: float | None) -> str:
    """上市為主（加權指數只算上市），上櫃只列合計（2026-12-30 使用者選的）"""
    a = x["上市"]
    share = f"{a['gross'] / 2 / total:.1%}" if total else "還沒公布"
    return "\n".join([f"🏦 *三大法人（上市）* {d:%m/%d}　億元", "", f"*合計 {yi(a['total'])}*", f"外資 {yi(a['foreign'])}", f"投信 {yi(a['trust'])}",
                      f"自營 {yi(a['self'] + a['hedge'])}（自行 {yi(a['self'])}、避險 {yi(a['hedge'])}）", f"法人成交比重 {share}", "",
                      f"上櫃合計 {yi(x['上櫃']['total'])}"])


def foreign(d: date) -> list[dict] | None:
    """外資每檔買賣超，只有上市（2026-12-30 使用者選的）；還沒公布回 None"""
    j = get("https://www.twse.com.tw/rwd/zh/fund/TWT38U", {"date": f"{d:%Y%m%d}"})
    if j.get("date") != f"{d:%Y%m%d}" or not j.get("data"):
        return None
    if j["fields"][1:3] != ["證券代號", "證券名稱"] or len(j["fields"]) != 12:
        raise ValueError("外資買賣超欄位跟以前不同")
    return [{"code": r[1].strip(), "name": r[2].strip(), "shares": _num(r[11]) or 0.0} for r in j["data"]
            if not re.fullmatch(r"0[3-8]\d{3}[0-9A-Z]", r[1].strip())]          # 權證：03～08 開頭六碼


def rank(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(買超, 賣超)，依股數排"""
    by = sorted((r for r in rows if r["shares"]), key=lambda r: -r["shares"])
    return [r for r in by if r["shares"] > 0][:TOP], [r for r in reversed(by) if r["shares"] < 0][:TOP]


def format_top(d: date, rows: list[dict], buy: bool, held: set[str]) -> str:
    clean = lambda s: re.sub(r"[*_`\[\]]", "", s)
    lots = lambda v: f"{'+' if v > 0 else '−'}{abs(v) / 1000:,.0f}"
    lines = [f"{'🔴' if buy else '🟢'} *上市外資{'買' if buy else '賣'}超前 {len(rows)} 名* {d:%m/%d}（張）", ""]
    lines += [f"{i}. {'📌' if r['code'] in held else ''}{r['code']} {clean(r['name'])} {lots(r['shares'])}" for i, r in enumerate(rows, 1)]
    return "\n".join(lines + ["", "含 ETF、不含權證｜📌 你的持股"])

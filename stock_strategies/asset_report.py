"""每日／每週／每月資產變化通知（本 fork 自訂，只通知）

上次通知時的淨資產記在 ~/.config/stock-alerts/report.json（只留在本機）。
市場漲跌＝淨資產變化－這段期間新投入的錢（holdings.json 的 flow）。
"""

import json
import os
import re
from datetime import date, timedelta

from .dashboard import INDEX, movers
from .ledger import DIVS, between
from .price_alert import DIR, load

REPORT_FILE = DIR / "report.json"


def wan(v: float) -> str:
    return f"{v / 1e4:,.1f} 萬"


def signed(v: float) -> str:
    icon = "▲ +" if v > 0 else "▼ -" if v < 0 else ""
    return icon + (f"{abs(v):,.0f} 元" if abs(v) < 1e4 else wan(abs(v)))


def baseline(kind: str, holdings: dict, closes: dict, data: dict, today: date) -> dict:
    """第一次通知沒有上次紀錄：用現在的持股回推（每日＝前一個收盤；每週＝上週五；每月＝上上個月底）"""
    def ref(cur, sample):
        if kind == "weekly":
            return (today - timedelta(days=today.weekday() + 3)).isoformat()
        if kind == "monthly":
            return ((today.replace(day=1) - timedelta(days=1)).replace(day=1) - timedelta(days=1)).isoformat()
        return max((d for d, _ in closes[sample] if d < cur), default=cur)
    tw = next((p["symbol"] for p in holdings["positions"] if p["currency"] != "USD"), INDEX)
    us = next((p["symbol"] for p in holdings["positions"] if p["currency"] == "USD"), INDEX)
    r = {"tw_date": ref(data["tw_date"] or "", tw), "us_date": ref(data["us_date"] or "", us), "flow": holdings.get("flow", 0)}
    r["estimated"] = True
    r["net"] = data["net"] - sum(m["change"] for m in movers(holdings, closes, data["fx"], r["tw_date"], r["us_date"]))
    return r


def snapshot(holdings: dict, data: dict) -> dict:
    return {"net": data["net"], "tw_date": data["tw_date"], "us_date": data["us_date"], "flow": holdings.get("flow", 0)}


def has_new_close(last: dict | None, data: dict) -> bool:
    return not last or (data["tw_date"] or "") > (last["tw_date"] or "") or (data["us_date"] or "") > (last["us_date"] or "")


def format_report(kind: str, holdings: dict, closes: dict, data: dict, last: dict, today: date, divs: list | None = None) -> str:
    weekly, monthly = kind == "weekly", kind == "monthly"
    title = {"daily": "每日", "weekly": "每週", "monthly": "每月"}[kind]
    span = {"daily": "今日", "weekly": "本週", "monthly": f"{(today.replace(day=1) - timedelta(days=1)).month} 月"}[kind]
    md = lambda s: s[5:].replace("-", "/") if s else "—"
    clean = lambda s: re.sub(r"[*_`\[\]]", "", s)
    flow = holdings.get("flow", 0) - last["flow"]
    divs = load(DIVS, []) if divs is None else divs
    div = between(divs, last["tw_date"] or "", data["tw_date"] or "", False) + between(divs, last["us_date"] or "", data["us_date"] or "", True)
    market = data["net"] - last["net"] - flow + div          # 除息後股價會少一截，把股利加回來才是真的漲跌
    mv = movers(holdings, closes, data["fx"], last["tw_date"], last["us_date"])
    part = lambda usd: sum(m["change"] for m in mv if (m["currency"] == "USD") == usd)
    idx = closes.get(INDEX)
    base = next((c for d, c in reversed(idx) if d <= last["tw_date"]), None) if idx else None
    tw_new, us_new = data["tw_date"] > last["tw_date"], data["us_date"] > last["us_date"]
    lines = [f"💼 *{title}資產* {today.strftime('%m/%d')}", "",
             f"淨資產 *{wan(data['net'])}*",
             f"{span}漲跌 {signed(market)}（{market / last['net']:+.2%}）"]
    if abs(flow) >= 1:
        lines.append(f"{'新投入' if flow > 0 else '賣出取回'} {wan(abs(flow))}（不算漲跌）")
    if div >= 1:
        lines.append(f"含除息股利 {div:,.0f} 元（之後才會入帳）")
    lines += ["", f"台股 {signed(part(False)) if tw_new else '休市'}" + (f"｜加權 {idx[-1][1]:,.0f}（{idx[-1][1] / base - 1:+.1%}）" if base and tw_new else ""),
              f"美股 {signed(part(True)) if us_new else '沒有新收盤'}"]
    n = 3 if kind == "daily" else 5
    for title, rows in (("漲最多", [m for m in mv if m["change"] > 0]), ("跌最多", [m for m in mv if m["change"] < 0])):
        if rows:
            lines += ["", f"*{title}*（依金額）"]
            lines += [f"• {clean(m['name'])} {m['pct']:+.1%}　{'+' if m['change'] > 0 else '-'}{abs(m['change']):,.0f} 元" for m in rows[:n]]
    lines += ["", f"未實現損益 {signed(data['pnl'])}（{data['pnl'] / data['cost']:+.1%}）"]
    m = data["margin"]
    if m and m["ratio"]:
        lines.append(f"融資維持率約 {m['ratio']:.0f}%" + ("　⚠️ 低於警戒" if m["ratio"] < m["warn"] else ""))
    near = [r for r in data["rules"] if r["hit"] or abs(r["gap"]) < 0.03]
    if near and not monthly:
        lines += ["", "*接近提醒價位*（3% 內）"]
        lines += [f"• {clean(r['name'])} " + ("已觸及" if r["hit"] else f"再{'漲' if r['gap'] > 0 else '跌'} {abs(r['gap']):.1%}")
                  + f" → {r['ma'] + ' ' if r['ma'] else ''}{r['level']:,.2f}" for r in near]
    if weekly:
        end = (today + timedelta(days=9)).isoformat()
        soon = [x for x in data["upcoming"] if x["date"] <= end]
        if soon:
            lines += ["", "*下週*"] + [f"• {md(x['date'])} {clean(x['text'])}" for x in soon]
    if last.get("estimated") and monthly:
        lines += ["", "這是第一次月報，漲跌用現在的持股回推，之後會用實際紀錄"]
    if data["dca_pending"]:
        lines += ["", f"📝 {data['dca_pending']} 筆定期定額扣款還沒加進持股，把最新張數和均價貼給 Claude 就會更新"]
    lines += ["", f"台股 {md(data['tw_date'])}、美股 {md(data['us_date'])} 收盤價"]
    return "\n".join(lines)


def save_report(state: dict) -> None:
    tmp = REPORT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(REPORT_FILE)

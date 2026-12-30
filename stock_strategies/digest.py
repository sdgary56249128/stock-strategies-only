"""傍晚的「今日整理」（2026-12-30 使用者：通知太多看不完）

一則取代：每個族群一則的選股、每日微台指、盤後籌碼。只寫今天有變的；完整內容在 Folio。
"""

import re
from datetime import date

from .dashboard import INDEX

WEEKDAY = "一二三四五六日"
clean = lambda s: re.sub(r"[*_`\[\]]", "", str(s))
sign = lambda v, f: f"{'+' if v > 0 else '−' if v < 0 else ''}{abs(v):{f}}"


def buys(signals: list[dict], today: date) -> dict | None:
    """今天的 BUY 名單跟上一次選股比；今天沒有選股結果回 None"""
    days = sorted({str(s["date"]) for s in signals}, reverse=True)
    if not days or days[0] != today.isoformat():
        return None
    pick = lambda d, act: {str(s["stock_id"]): s for s in signals if str(s["date"]) == d and str(s["action"]).upper() == act}
    now, old = pick(days[0], "BUY"), pick(days[1], "BUY") if len(days) > 1 else {}
    score = lambda s: -float(s.get("signal_score") or 0)
    return {"buy": len(now), "watch": len(pick(days[0], "WATCH")),
            "new": [s["name"] for s in sorted(now.values(), key=score) if str(s["stock_id"]) not in old],
            "gone": [s["name"] for k, s in old.items() if k not in now]}


def market_line(closes: list) -> str:
    c = [v for _, v in closes]
    text = f"加權 {c[-1]:,.0f}（{sign(c[-1] / c[-2] - 1, '.1%')}）"
    for n, name in ((20, "月線"), (60, "季線")):
        if len(c) >= n:
            gap = c[-1] / (sum(c[-n:]) / n) - 1
            text += f"｜{'高於' if gap >= 0 else '低於'}{name} {abs(gap):.1%}"
    return text


def warnings(deep: dict, seen: list[str]) -> tuple[dict[str, list[str]], list[str]]:
    """(這次新出現的 ⚠, 目前全部 ⚠)；同一件事持續中不重複說，消失後再出現才又算新的"""
    now, new = [], {}
    for code, x in deep.items():
        for n in x["notes"]:
            if n["warn"]:
                k = f"{code}|{n['key']}"
                now.append(k)
                if k not in seen:
                    new.setdefault(code, []).append(n["text"])
    return new, now


def build(today: date, data: dict, closes: dict, deep: dict, fut: str | None, picks: dict | None, new: dict) -> str:
    out = [f"📋 *今日整理* {today:%m/%d}（{WEEKDAY[today.weekday()]}）", ""]
    if INDEX in closes:
        out.append(market_line(closes[INDEX]))
    out += [fut or "外資台指期抓不到", ""]
    held = {p["code"]: p for p in data["positions"] if p["kind"] == "台股個股" and p["price"] is not None}
    if data["missing"]:
        out += ["⚠️ 抓不到價格：" + "、".join(data["missing"]), ""]
    if held:
        out.append("*你的台股個股*（外資／投信，張）")
        for c, p in sorted(held.items(), key=lambda kv: kv[1]["day_pct"]):
            i = (deep.get(c) or {}).get("inst")
            flow = f"{sign(i['foreign']['day'], ',')}／{sign(i['trust']['day'], ',')}" + ("" if i["date"] == today.isoformat() else f"（{i['date'][5:].replace('-', '/')}）") if i else "法人抓不到"
            out.append(f"• {clean(p['name'])} {sign(p['day_pct'], '.1%')}　{flow}")
        out.append("")
    if new:
        names = {p["code"]: p["name"] for p in data["positions"]}
        out += ["⚠️ *新的留意*"] + [f"• {clean(names.get(c, c))}：{clean('；'.join(t))}" for c, t in new.items()] + [""]
    near = [r for r in data["rules"] if not r["hit"] and abs(r["gap"]) < .03]
    if near:
        out += ["🔔 *接近提醒價*（3% 內）"] + [f"• {clean(r['name'])} 再{'漲' if r['gap'] > 0 else '跌'} {abs(r['gap']):.1%}：{clean(r['text'])}" for r in near] + [""]
    if picks is None:
        out.append("*選股* 今天沒有結果")
    else:
        out.append(f"*選股* BUY {picks['buy']}、WATCH {picks['watch']}")
        out += [f"{t}：{'、'.join(map(clean, v))}" for t, v in (("新增 BUY", picks["new"]), ("移出 BUY", picks["gone"])) if v]
        if not picks["new"] and not picks["gone"]:
            out.append("BUY 名單沒有變")
    return "\n".join([*out, "", "完整內容在 Folio"])

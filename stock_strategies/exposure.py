"""真正的比重：把 ETF 裡的股票拆開，跟直接持有的合起來算（本 fork 自訂，只顯示）

0050、00981A、00919、00878 用成分股資料；00631L 是台灣 50 的兩倍，照 0050 拆再乘 2。
00685L（加權指數兩倍）、VOO、QQQ 等沒有成分股資料的不拆，列在 unknown。台積電 ADR 併入台積電。
"""

import re

SAME = {"TSM": "2330"}
LEVERAGED = {"00631L": ("0050", 2), "00685L": (None, 2)}
ELEC = re.compile("半導體|電子|電腦|光電|通信|資訊|電機")


def look_through(positions: list[dict], etfs: list[dict], industry: dict[str, str]) -> dict:
    """金額都是台幣；share＝占持股總值"""
    inside = {e["fund"]: e["holdings"] for e in etfs if e["holdings"]}
    rows, unknown, extra, gross = {}, {}, 0.0, 0.0

    def add(code, name, key, v):
        r = rows.setdefault(code, {"code": code, "name": name, "direct": 0.0, "via": 0.0})
        r[key] += v
    for p in positions:
        if p["price"] is None:
            continue
        v, code = p["value"], p["code"]
        gross += v
        base, times = LEVERAGED.get(code, (code, 1))
        extra += v * (times - 1)
        if base in inside:
            for h in inside[base]:
                add(h["code"], h["name"], "via", v * times * h["weight"] / 100)
        elif p["kind"].endswith("ETF"):
            unknown[p["name"]] = unknown.get(p["name"], 0) + v * times
        else:
            c = SAME.get(code, code)
            add(c, "台積電" if c == "2330" else p["name"], "direct", v)
    if not gross:
        return {"top": [], "unknown": [], "elec": None, "exposure": None}
    top = sorted(({**r, "share": (r["direct"] + r["via"]) / gross} for r in rows.values()), key=lambda r: -r["share"])
    known = [r for r in top if r["code"] in industry]
    return {"top": top[:10], "unknown": [{"name": n, "share": v / gross} for n, v in sorted(unknown.items(), key=lambda x: -x[1])],
            "elec": sum(r["share"] for r in known if ELEC.search(industry[r["code"]])) if known else None, "exposure": gross + extra}

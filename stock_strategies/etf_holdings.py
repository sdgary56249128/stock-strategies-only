"""ETF 每日成分股追蹤（本 fork 自訂，只通知、不影響選股分數）

資料：投信官網公開的每日持股
  00981A 統一投信 https://www.ezmoney.com.tw/ETF/Fund/Info?fundCode=49YTW
  0050   元大投信 https://www.yuantaetfs.com/product/detail/0050/ratio
  00919  群益投信 https://www.capitalfund.com.tw/etf/product/detail/195/portfolio
  （00878 國泰投信的資料 API 拒絕程式存取；網頁改用投信公會月報、季報，見 etf_sitca.py）
每個資料日存一份 data/etf/<代號>/<資料日>.csv（公開資料，跟著每日上傳進 git，之後可回測）。

00981A 是主動選股：列出新增、刪除、加減碼。申購會讓所有股票的股數一起變多，
所以加減碼用「每一受益單位的股數」比，估算對比重的影響；影響 ≥ MIN_EFFECT 或自己持有的才列出。
0050、00919 跟著指數：只在換成分股時通知。
"""

import csv
import html
import json
import re
from pathlib import Path

import requests

DIR = Path(__file__).resolve().parent.parent / "data" / "etf"
FUNDS = {"00981A": "主動統一台股增長", "0050": "元大台灣50", "00919": "群益台灣精選高息"}
ACTIVE = {"00981A"}
MIN_EFFECT = 0.1            # 百分點；訊息裡會寫出來
FIELDS = ["code", "name", "weight", "shares", "units"]


# ---------- 抓資料 ----------

def _get(url: str) -> str:
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=40)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def parse_ezmoney(page: str) -> tuple[str, list[dict]]:
    m = re.search(r'id="DataAsset"[^>]*data-content="([^"]*)"', page)
    if not m:
        raise ValueError("統一投信網頁找不到持股資料")
    assets = {a["AssetCode"]: a for a in json.loads(html.unescape(m[1]))}
    details = assets["ST"]["Details"]
    rows = [{"code": d["DetailCode"].strip(), "name": d["DetailName"].strip(), "weight": float(d["NavRate"]),
             "shares": int(d["Share"]), "units": int(assets["OUT_UNIT"]["Value"])} for d in details]
    return max(d["TranDate"] for d in details)[:10], rows


def _skip_string(s: str, i: int) -> int:
    """s[i] 是開頭引號；回傳結尾引號的下一個位置"""
    q, i = s[i], i + 1
    while s[i] != q:
        i += 2 if s[i] == "\\" else 1
    return i + 1


def _close(s: str, i: int) -> int:
    """s[i] 是開括號；回傳對應的關括號位置（略過字串內容）"""
    depth = 0
    while True:
        if s[i] in "\"'":
            i = _skip_string(s, i)
            continue
        if s[i] in "([{":
            depth += 1
        elif s[i] in ")]}":
            depth -= 1
            if depth == 0:
                return i
        i += 1


def _split(s: str) -> list[str]:
    """依最外層逗號切開"""
    out, start, i = [], 0, 0
    while i < len(s):
        if s[i] in "\"'":
            i = _skip_string(s, i)
        elif s[i] in "([{":
            i = _close(s, i) + 1
        else:
            if s[i] == ",":
                out.append(s[start:i])
                start = i + 1
            i += 1
    return out + [s[start:]]


def parse_yuanta(page: str) -> tuple[str, list[dict]]:
    """元大網頁把資料包成 window.__NUXT__=(function(a,b,…){…}(值1,值2,…))；只當文字解析，不執行"""
    d = re.search(r"基金權重-股票.*?(20\d\d)/(\d\d)/(\d\d)", page, re.S)
    p = page.find("window.__NUXT__=(function(")
    if p < 0 or not d:
        raise ValueError("元大投信網頁找不到持股資料")
    a = page.index("(", page.index("function", p))
    b = _close(page, a)
    body = page.index("{", b)
    end = _close(page, body)
    args = page.index("(", end)
    names = page[a + 1:b].split(",")
    values = dict(zip(names, _split(page[args + 1:_close(page, args)])))

    def val(token: str):
        t = values.get(token, token).strip()
        if t.startswith('"'):
            return json.loads(t)
        return float(t)                      # JS 的 .9 也能轉

    k = page.index("StockWeights:[", body) + len("StockWeights:")
    rows = []
    for item in _split(page[k + 1:_close(page, k)]):
        kv = dict(x.split(":", 1) for x in _split(item.strip()[1:-1]))
        rows.append({"code": str(val(kv["code"])).strip(), "name": str(val(kv["name"])).strip(),
                     "weight": val(kv["weights"]), "shares": int(val(kv["qty"])), "units": 0})
    return "-".join(d.groups()), rows


def parse_capital(data: dict) -> tuple[str, list[dict]]:
    """date1 是申購買回清單適用日，date2 是持股資料日"""
    pcf = data["data"]["pcf"]
    return pcf["date2"], [{"code": s["stocNo"].strip(), "name": s["stocName"].strip(), "weight": float(s["weight"]),
                           "shares": int(s["share"]), "units": int(pcf["totUnit"])} for s in data["data"]["stocks"]]


def fetch(fund: str) -> tuple[str, list[dict]]:
    if fund == "00981A":
        d, rows = parse_ezmoney(_get("https://www.ezmoney.com.tw/ETF/Fund/Info?fundCode=49YTW"))
    elif fund == "00919":
        r = requests.post("https://www.capitalfund.com.tw/CFWeb/api/etf/buyback", json={"fundId": "195", "date": None},
                          headers={"User-Agent": "Mozilla/5.0"}, timeout=40)
        r.raise_for_status()
        d, rows = parse_capital(r.json())
    else:
        d, rows = parse_yuanta(_get("https://www.yuantaetfs.com/product/detail/0050/ratio"))
    total = sum(r["weight"] for r in rows)
    if len(rows) < 10 or not 50 <= total <= 110:
        raise ValueError(f"持股資料不完整（{len(rows)} 檔，合計 {total:.1f}%）")
    return d, rows


# ---------- 存檔 ----------

def read(file: Path) -> list[dict]:
    with file.open(encoding="utf-8", newline="") as f:
        return [{**r, "weight": float(r["weight"]), "shares": int(r["shares"]), "units": int(r["units"])}
                for r in csv.DictReader(f)]


def last_saved(fund: str) -> tuple[str, list[dict]] | None:
    files = sorted((DIR / fund).glob("*.csv"))
    return (files[-1].stem, read(files[-1])) if files else None


def save(fund: str, day: str, rows: list[dict]) -> None:
    (DIR / fund).mkdir(parents=True, exist_ok=True)
    with (DIR / fund / f"{day}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)


# ---------- 比對 ----------

def diff(old: list[dict], new: list[dict]) -> dict:
    """added／removed／changed；changed 每筆有 pct（每單位股數變化）、effect（對比重的影響，百分點）、lots（張）"""
    o, n = {r["code"]: r for r in old}, {r["code"]: r for r in new}
    changed = []
    for c in o.keys() & n.keys():
        a, b = o[c], n[c]
        if a["shares"] <= 0 or b["shares"] <= 0 or a["shares"] == b["shares"]:
            continue
        ratio = b["shares"] / a["shares"]
        if a["units"] and b["units"]:
            ratio *= a["units"] / b["units"]
        changed.append({**b, "old_weight": a["weight"], "pct": ratio - 1, "effect": b["weight"] * (1 - 1 / ratio),
                        "lots": (b["shares"] - a["shares"]) / 1000})
    return {"added": sorted((n[c] for c in n.keys() - o.keys()), key=lambda r: -r["weight"]),
            "removed": sorted((o[c] for c in o.keys() - n.keys()), key=lambda r: -r["weight"]),
            "changed": sorted(changed, key=lambda r: -abs(r["effect"]))}


def format_fund(fund: str, old_day: str, day: str, d: dict, mine: set[str]) -> str | None:
    """沒有要通知的內容回 None"""
    def label(r):
        star = "⭐ " if r["code"] in mine else ""
        return star + re.sub(r"[*_`\[\]]", "", f"{r['code']} {r['name']}")   # 「國巨*」會弄壞 Markdown

    active = fund in ACTIVE
    show = [r for r in d["changed"] if abs(r["effect"]) >= MIN_EFFECT or (r["code"] in mine and abs(r["pct"]) >= 0.005)]
    show = show if active else []
    if not (d["added"] or d["removed"] or show):
        return None
    md = lambda s: s[5:].replace("-", "/")
    lines = [f"📦 *{fund} {FUNDS[fund]}* {md(old_day)} → {md(day)}"]
    for title, rows in (("🆕 *新增*", d["added"]), ("❌ *刪除*", d["removed"])):
        if rows:
            lines += ["", title]
            verb = "比重" if "新增" in title else "原比重"
            lines += [f"• {label(r)}　{verb} {r['weight']:.2f}%（{r['shares'] / 1000:,.0f} 張）" for r in rows]
    for title, rows in (("🔺 *加碼*", [r for r in show if r["effect"] > 0]),
                        ("🔻 *減碼*", [r for r in show if r["effect"] < 0])):
        if rows:
            lines += ["", title]
            lines += [f"• {label(r)}　{r['pct']:+.1%}（{r['lots']:+,.0f} 張）｜比重 {r['old_weight']:.2f} → {r['weight']:.2f}%"
                      for r in rows]
    if active:
        rest = len(d["changed"]) - len(show)
        lines += ["", f"% 已扣掉申購贖回的影響；只列影響比重 {MIN_EFFECT} 個百分點以上或你持有的"
                      + (f"，另有 {rest} 檔小幅變動" if rest else "")]
    return "\n".join(lines)

"""持股與追蹤清單的重大訊息（本 fork 自訂，只顯示、不影響選股）

即時：公開資訊觀測站首頁清單，一個請求就有當天所有公司；只有自己的股票才另外抓內文。
補漏：證交所、櫃買中心開放資料（每天一次，內容是前一、兩天的）。
頻率：交易日 09:00～13:30 每 5 分鐘、到 22:00 每 10 分鐘，其餘不查。連續失敗改 30 分鐘、1 小時；
被拒絕（403／429 或不是資料的頁面）當天就停，不換身分、不繞過。
存檔在 ~/.config/stock-alerts/news/<日期>.json（看得出持股，所以不放 repo）。
"""

import html
import json
import os
import re
import time
from datetime import date, datetime, timedelta

import requests

from . import market_calendar
from .oplog import note
from .price_alert import DIR, load

NEWS = DIR / "news"
STATE = NEWS / "state.json"
API = "https://mops.twse.com.tw/mops/api/"
OPEN = ("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O")
HEADERS = {"User-Agent": "Mozilla/5.0"}
# 依主旨關鍵字分類，由上往下第一個符合的為準
TAGS = [("留意", r"處置|注意交易|減資|停工|停業|火災|火警|爆炸|資安|駭客|違約|訴訟|仲裁|裁罰|罰鍰|下市|下櫃|終止上[市櫃]|全額交割|停止(買賣|交易)|重編|減損|虧損|解任|辭任|跳票|退票|重整|破產"),
        ("籌資", r"現金增資|增資發行|公司債|私募|存託憑證"), ("法說", r"法人說明會|投資人說明會|法說會|投資論壇|業績說明"),
        ("庫藏股", r"庫藏股|買回(公司|本公司)?股份"), ("財報", r"營收|營業收入|財務報告|財務報表|自結|盈餘"), ("股利", r"股利|除息|除權|配息"), ("澄清", r"澄清|媒體報導|報導")]


class Refused(Exception):
    pass


def clean(s) -> str:
    return re.sub(r"\s*[\r\n]+\s*", "", html.unescape(str(s or ""))).strip()


def tag(subject: str) -> str:
    return next((t for t, p in TAGS if re.search(p, subject)), "")


def key(x: dict) -> tuple:
    return x["code"], x["time"], re.sub(r"\s", "", x["subject"])


def parse_live(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        y, m, d = r["date"].split("/")
        out.append({"date": f"{int(y) + 1911}-{m}-{d}", "time": r["time"][:5], "code": str(r["companyId"]).strip(),
                    "name": clean(r["companyAbbreviation"]), "subject": clean(r["subject"]), "ref": r["url"]["parameters"]})
    return out


def parse_open(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        r = {k.strip(): v for k, v in r.items()}
        t = str(r["發言時間"]).zfill(6)
        out.append({"date": market_calendar.roc(str(r["發言日期"])), "time": f"{t[:2]}:{t[2:4]}",
                    "code": str(r.get("公司代號") or r.get("SecuritiesCompanyCode")).strip(),
                    "name": clean(r.get("公司名稱") or r.get("CompanyName")), "subject": clean(r["主旨"]),
                    "text": html.unescape(str(r["說明"])).replace("\r\n", "\n").strip()})
    return out


def write(path, obj):
    NEWS.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def save(items: list[dict]):
    """併入每天的檔案；已有的只補內文"""
    by = {}
    for x in items:
        by.setdefault(x["date"], []).append(x)
    for d, xs in by.items():
        f = NEWS / f"{date.fromisoformat(d)}.json"
        old = load(f, [])
        have = {key(x): x for x in old}
        before = json.dumps(old, ensure_ascii=False)
        for x in xs:
            have[key(x)] = {**x, **{k: v for k, v in have.get(key(x), {}).items() if v}}
        new = list(have.values())
        if json.dumps(new, ensure_ascii=False) != before:
            write(f, new)


def post(path: str, body: dict) -> dict:
    r = requests.post(API + path, json=body, headers=HEADERS, timeout=30)
    if r.status_code in (401, 403, 429):
        raise Refused(f"HTTP {r.status_code}")
    r.raise_for_status()
    try:
        j = r.json()
    except ValueError:
        raise Refused("回應不是資料") from None
    if j.get("code") != 200:
        raise RuntimeError(f"代碼 {j.get('code')}")
    return j["result"]


def detail(ref: dict, subject: str) -> str:
    rows = post("t05sr01_1_detail", ref)["data"]
    same = [r for r in rows if re.sub(r"\s", "", r[6]) == re.sub(r"\s", "", subject)]
    return str((same or rows)[0][9]).replace("\r\n", "\n").strip()


def poll(codes: set[str]):
    """抓當天清單，並補上自己股票的內文（每則最多試 3 次）"""
    items = parse_live(post("home_page/t05sr01_1", {"count": "0", "marketKind": ""}).get("data") or [])
    save(items)
    for d in {x["date"] for x in items}:
        f = NEWS / f"{d}.json"
        rows = load(f, [])
        for x in rows:
            if x["code"] in codes and not x.get("text") and x.get("ref") and x.get("tries", 0) < 3:
                time.sleep(3)
                x["tries"] = x.get("tries", 0) + 1
                try:
                    x["text"] = detail(x["ref"], x["subject"])
                finally:
                    write(f, rows)


def backfill() -> bool:
    ok = True
    for u in OPEN:
        try:
            r = requests.get(u, headers=HEADERS, timeout=40)
            r.raise_for_status()
            save(parse_open(r.json()))
        except Exception as e:
            note("公告補抓失敗", e)
            ok = False
    return ok


def interval(now: datetime, closed: set[date]) -> int | None:
    """這個時間該隔幾秒查一次；None＝不查"""
    t = now.strftime("%H:%M")
    if now.weekday() >= 5 or now.date() in closed or not "09:00" <= t < "22:00":
        return None
    return 300 if t < "13:30" else 600


def tick(now: datetime, codes) -> None:
    """每分鐘呼叫一次；codes 是回傳代號集合的函式，要查時才呼叫"""
    st, today, ts = load(STATE, {}), now.date().isoformat(), now.timestamp()
    if st.get("backfill") != today and now.hour >= 8 and ts >= st.get("backfill_next", 0):
        st |= {"backfill": today} if backfill() else {"backfill_next": ts + 3600}
        write(STATE, st)
    closed, _ = market_calendar.closed_days(json.loads(market_calendar.FILE.read_text(encoding="utf-8")))
    gap = interval(now, closed)
    if gap is None or st.get("refused") == today or ts < st.get("next", 0):
        return
    try:
        poll(codes())
        st |= {"ok": now.strftime("%Y-%m-%d %H:%M"), "fails": 0, "refused": None, "next": ts + gap - 5}
    except Refused as e:
        print(f"公告被拒絕，今天停止查詢：{e}", flush=True)
        st["refused"] = today
    except Exception as e:
        n = st.get("fails", 0) + 1
        print(f"公告更新失敗第 {n} 次：{type(e).__name__}", flush=True)
        st |= {"fails": n, "next": ts + (gap if n == 1 else 1800 if n == 2 else 3600)}
    write(STATE, st)


def view(mine: set[str], watch: set[str], today: str) -> dict:
    """自己股票的公告，新到舊；同一則在不同來源只留一筆"""
    out, seen = [], set()
    for f in sorted(NEWS.glob("20*.json"), reverse=True):
        for x in sorted(load(f, []), key=lambda x: x["time"], reverse=True):
            if x["code"] in mine | watch and key(x) not in seen:
                seen.add(key(x))
                out.append({k: x.get(k) for k in ("date", "time", "code", "name", "subject", "text")}
                           | {"mine": x["code"] in mine, "tag": tag(x["subject"])})
    st = load(STATE, {})
    state = "refused" if st.get("refused") == today else "failing" if st.get("fails", 0) >= 2 else "ok"
    return {"items": out, "ok": st.get("ok"), "state": state}

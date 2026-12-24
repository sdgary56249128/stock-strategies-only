"""抓「當時全市場」的歷史資料，含後來下市的股票（研究用，存 research/data/market/，不進 git）

.venv/bin/python -m research.fetch_market_history
- 每月選股日（11 日起第一個交易日）和下一個交易日的全部上市股票收盤、成交金額
- 除權息參考價、減資、面額變更：把股價接成含息報酬
- 每月營收彙總表（公開資訊觀測站，含當時所有上市公司）；加權報酬指數（FinMind）
已抓過的跳過，可中斷後重跑。每次間隔 5 秒；網站回 401／403／429 或不是資料就停止，不繞過。只含上市，不含上櫃。
"""

import json
import re
import sys
import time

import pandas as pd
import requests

from research.backtest_portfolio import PRICE_DIR, read_prices

OUT = PRICE_DIR.parent / "market"
H = {"User-Agent": "Mozilla/5.0"}
TWSE = "https://www.twse.com.tw/rwd/zh/"
FIRST = "2015-01-01"


class Refused(Exception):
    pass


def get(url: str, **params):
    for k in range(4):
        time.sleep(5 if not k else 60 * k)
        try:
            r = requests.get(url, params=params, headers=H, timeout=60)
        except requests.RequestException as e:
            print(f"  連線失敗，等一下再試：{type(e).__name__}", flush=True)
            continue
        if r.status_code in (401, 403, 429):
            raise Refused(f"HTTP {r.status_code}")
        if r.ok:
            return r
    raise Refused("連續失敗 4 次")


def table(url: str, **params) -> dict:
    r = get(url, response="json", **params)
    try:
        return r.json()
    except ValueError:
        raise Refused("回應不是資料") from None


def num(v):
    return pd.to_numeric(pd.Series(v).astype(str).str.replace(",", ""), errors="coerce").to_numpy()


def days() -> list[str]:
    idx = pd.Series(read_prices(PRICE_DIR / "TAIEX.parquet").index)
    idx = idx[idx >= FIRST].reset_index(drop=True)
    out = []
    for _, g in idx[idx.dt.day >= 11].groupby(idx.dt.to_period("M")):
        i = g.index[0]
        out += [f"{d:%Y%m%d}" for d in idx.iloc[i:i + 2]]
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    todo = [d for d in days() if not (OUT / f"day_{d}.parquet").exists()]
    print(f"行情要抓 {len(todo)} 天", flush=True)
    for n, d in enumerate(todo, 1):
        j = table(TWSE + "afterTrading/MI_INDEX", date=d, type="ALLBUT0999")
        t = next((t for t in j.get("tables", []) if "證券代號" in (t.get("fields") or [])), None)
        if j.get("date") != d or not t:
            print(f"  {d} 沒有資料：{j.get('stat')}", flush=True)
            continue
        f = pd.DataFrame(t["data"], columns=t["fields"])
        pd.DataFrame({"stock_id": f["證券代號"].str.strip(), "name": f["證券名稱"].str.strip(), "close": num(f["收盤價"]),
                      "amount": num(f["成交金額"])}).to_parquet(OUT / f"day_{d}.parquet")
        if n % 25 == 0:
            print(f"  {n}/{len(todo)}", flush=True)
    for name, path in (("exright", "exRight/TWT49U"), ("reduce", "reducation/TWTAUU"), ("par", "change/TWTB8U")):
        for y in range(2015, 2027):
            f = OUT / f"{name}_{y}.json"
            if not f.exists():
                j = table(TWSE + path, startDate=f"{y}0101", endDate=f"{y}1231")
                f.write_text(json.dumps({"fields": j.get("fields"), "data": j.get("data") or []}, ensure_ascii=False), encoding="utf-8")
    print("除權息、減資、面額完成", flush=True)
    for p in pd.period_range("2014-01", "2026-11", freq="M"):
        f = OUT / f"rev_{p}.parquet"
        if f.exists():
            continue
        r = get(f"https://mopsov.twse.com.tw/nas/t21/sii/t21sc03_{p.year - 1911}_{p.month}_0.html")
        rows = re.findall(r"<td[^>]*>\s*(\d{4})\s*</td>\s*<td[^>]*>[^<]*</td>\s*<td[^>]*>([^<]*)</td>", r.content.decode("big5", errors="replace"), re.I)
        if len(rows) < 300:
            print(f"  {p} 營收只解析到 {len(rows)} 檔，不存", flush=True)
            continue
        x = pd.DataFrame({"stock_id": [a for a, _ in rows], "revenue": num([b.replace("&nbsp;", "").strip() for _, b in rows])})
        x.drop_duplicates("stock_id").to_parquet(f)
    print("營收完成", flush=True)
    from research.fetch_data import H as FH, URL
    j = requests.get(URL, headers=FH, timeout=60, params={"dataset": "TaiwanStockTotalReturnIndex", "data_id": "TAIEX", "start_date": FIRST}).json()
    pd.DataFrame(j["data"]).to_parquet(OUT / "taiex_tr.parquet")
    print("✅ 全部完成", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Refused as e:
        sys.exit(f"⚠️ 網站拒絕，停止：{e}")

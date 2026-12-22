"""更新私人持股設定 ~/.config/stock-alerts/holdings.json（本 fork 自訂；使用者回報進出時用）

uv run python holdings_edit.py buy  --account "台股帳戶 2" --symbol 0050.TW --shares 33 --price 90.5
uv run python holdings_edit.py sell --account "台股帳戶 1" --symbol 2345.TW --shares 80 --price 1700
uv run python holdings_edit.py set  --account 美股定期定額 --symbol QQQ --shares 6.05 --cost 661.5     # 照券商顯示的股數、均價
融資部位加 --margin；sell 依比例還融資。新標的的 buy 要加 --name、--group。
改之前先備份成 holdings.json.bak；flow 記錄新投入的錢，讓通知能把漲跌和加碼分開。
"""

import argparse
import json
import os
import shutil

from stock_strategies.dashboard import FX, HOLDINGS_FILE
from stock_strategies.price_alert import fetch_closes, load
from stock_strategies.trading_calendar import taipei_today


def apply(h: dict, op: str, account: str, symbol: str, shares: float, price: float, fx: float, *, margin: bool = False,
          loan: float = 0, name: str | None = None, group: str | None = None, today: str = "") -> str:
    """直接修改 h；price 在 set 時是新的平均成本。回傳說明"""
    if shares < 0 or price < 0:
        raise ValueError("股數和價格不能是負的")
    found = [p for p in h["positions"] if p["account"] == account and p["symbol"] == symbol and bool(p.get("loan")) == margin]
    if len(found) > 1:
        raise ValueError("找到多筆相同部位")
    p = found[0] if found else None
    if p is None:
        if op != "buy" or not name or not group:
            raise ValueError("找不到這個部位；新買進要用 buy 並加上 --name、--group")
        p = {"account": account, "symbol": symbol, "name": name, "shares": 0, "cost": 0,
             "currency": "TWD" if symbol.endswith((".TW", ".TWO")) else "USD", "loan": 0, "group": group, "note": ""}
        h["positions"].append(p)
    rate = fx if p["currency"] == "USD" else 1
    before = f"{p['shares']:g} 股@{p['cost']:g}"
    if op == "buy":
        flow = shares * price * rate - loan
        p["cost"] = (p["shares"] * p["cost"] + shares * price) / (p["shares"] + shares)
        p["shares"] += shares
        p["loan"] = p.get("loan", 0) + loan
    elif op == "sell":
        if shares > p["shares"] + 1e-9:
            raise ValueError(f"只有 {p['shares']:g} 股，不能賣 {shares:g} 股")
        repaid = p.get("loan", 0) * shares / p["shares"]
        flow = -(shares * price * rate - repaid)
        p["shares"] = round(p["shares"] - shares, 6)
        p["loan"] = p.get("loan", 0) - repaid
    else:
        flow = (shares * price - p["shares"] * p["cost"]) * rate
        p["shares"], p["cost"] = shares, price
    if p["shares"] == 0:
        h["positions"].remove(p)
    h["flow"] = h.get("flow", 0) + flow
    h["updated"] = today or h.get("updated")
    return f"{p['name']}（{account}）{before} → {p['shares']:g} 股@{p['cost']:g}，新投入 {flow:+,.0f} 元"


def main():
    a = argparse.ArgumentParser()
    a.add_argument("op", choices=["buy", "sell", "set"])
    for x in ("account", "symbol"):
        a.add_argument("--" + x, required=True)
    a.add_argument("--shares", type=float, required=True)
    a.add_argument("--price", "--cost", dest="price", type=float, required=True)
    a.add_argument("--loan", type=float, default=0)
    a.add_argument("--margin", action="store_true")
    a.add_argument("--name")
    a.add_argument("--group")
    v = a.parse_args()
    h = load(HOLDINGS_FILE)
    fx = 1.0 if v.symbol.endswith((".TW", ".TWO")) else fetch_closes(FX)[-1][1]
    print(apply(h, v.op, v.account, v.symbol, v.shares, v.price, fx, margin=v.margin, loan=v.loan, name=v.name,
                group=v.group, today=taipei_today().isoformat()))
    shutil.copy2(HOLDINGS_FILE, HOLDINGS_FILE.with_suffix(".json.bak"))
    tmp = HOLDINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(HOLDINGS_FILE)
    if v.margin or v.loan:
        print("⚠️ 融資有變動：config.json 的 margin（loan、collateral）和提醒規則也要改")


if __name__ == "__main__":
    main()

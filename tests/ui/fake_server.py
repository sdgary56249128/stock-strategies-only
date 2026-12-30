"""介面檢查用的假伺服器：資料全是編的，不讀真的持股，也不連外部服務

.venv/bin/python tests/ui/fake_server.py     # http://127.0.0.1:8797
/mode/ok、/mode/fail（全部 503）、/mode/empty（沒有內容）、/mode/slow（回應慢 1.5 秒）、/mode/newpage（網頁有新版本）、/mode/stale（一直在更新）
"""

import json
import sys
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from stock_strategies import dashboard as db, exposure, ledger, rotation  # noqa: E402

PORT, MODE = 8797, {"now": "ok"}
TODAY = date(2026, 12, 23)
DAYS = [d for i in range(200, 0, -1) if (d := TODAY - timedelta(days=i - 1)).weekday() < 5]
wave = lambda base, k: [(d.isoformat(), round(base * (1 + ((i * k) % 17 - 8) / 100 + i / 900), 2)) for i, d in enumerate(DAYS)]
TW = [("1101.TW", "甲股份有限公司"), ("2202.TW", "乙電子"), ("3303.TWO", "丙光電"), ("0099.TW", "測試高股息成長精選")]
HOLD = {"updated": "2026-12-22", "dca": [{"name": "0099", "amount": 3000, "currency": "TWD", "days": [7, 28]}], "positions": [
    *({"account": "A", "symbol": s, "name": n, "shares": 1000 * (i + 1), "cost": 90 + i * 30, "currency": "TWD", "loan": 60000 if i == 1 else 0,
       "group": "個股"} for i, (s, n) in enumerate(TW)),
    {"account": "B", "symbol": "AAAA", "name": "測試公司", "shares": 12.5, "cost": 100, "currency": "USD", "group": "美股"},
    {"account": "B", "symbol": "BBB", "name": "Test ETF", "shares": 3, "cost": 400, "currency": "USD", "group": "定期定額"}]}
CLOSES = {**{s: wave(100 + i * 25, i + 3) for i, (s, _) in enumerate(TW)}, "AAAA": wave(110, 5), "BBB": wave(420, 7),
          "TWD=X": [(d.isoformat(), 31.0) for d in DAYS], "^TWII": wave(30000, 2)}
CFG = {"rules": [{"symbol": s, "name": n, "op": op, "level": lv, "text": "這是測試用的提醒文字，長一點看看會不會換行"}
                 for s, n in TW[:3] for op, lv in (("below", "ma20"), ("above", 190))],
       "margin": {"loan": 60000, "warn": 180, "collateral": {"2202.TW": 2000}}, "monthly": [{"day": 25, "text": "轉帳"}]}


def data(empty: bool) -> dict:
    out = db.build(HOLD, {} if empty else CFG, {}, CLOSES, [], TODAY)
    out["history"] = [] if empty else out["backcast"][-30:]
    names = [f"成分{i}" for i in range(30)]
    out["etf"] = [] if empty else [{"fund": f, "name": f"測試 ETF {f}", "date": "2026-12-22", "count": 30, "active": f == "00981A", "changes": None,
        "own": None, "info": {"price": 25.5, "day_pct": -.012, "spark": [1, 3, 2, 5, 4], "returns": [["近 1 個月", -.03], ["近 3 個月", .05], ["近 6 個月", .1], ["今年", .2]],
                              "yield": .06, "div_last": ["2026-10-20", .5]},
        "holdings": [{"code": str(1101 + i), "name": n, "weight": 10 - i / 4, "mine": i == 0, "price": 100 + i, "date": "2026-12-23", "day_pct": (i % 5 - 2) / 100} for i, n in enumerate(names)]}
        for f in ("0050", "00981A")]
    out["days"] = [] if empty else [{"date": (TODAY + timedelta(days=i * 3)).isoformat(), "end": None, "kind": k, "title": f"{k}測試日", "note": "說明文字", "est": i % 2 == 0}
                                    for i, k in enumerate(["結算", "調整", "休市", "美國", "持股"] * 2)]
    out["flags"] = {"error": False, "items": [] if empty else [{"code": "1101", "name": "甲股份有限公司", "kind": "處置", "day": "2026-12-22", "start": "2026-12-23",
                    "end": "2026-12-30", "text": "連續三次；約每 5 分鐘撮合一次"}]}
    divs = [] if empty else [{"symbol": "0099.TW", "name": "測試高股息成長精選", "ex": "2026-12-22", "per": .35, "shares": 4000, "currency": "TWD", "amount": 1400}]
    trades = {} if empty else {"trades": [{"date": "2026-12-21", "op": "sell", "name": "乙電子", "shares": 100, "price": 150, "flow": -15000, "realized": 3000}]}
    out["ledger"] = ledger.summary(out["net"], {} if empty else dict(out["history"]), trades, divs, "2026-12-23")
    out["exposure"] = exposure.look_through(out["positions"], out["etf"], {"1101": "半導體業", "2202": "電子零組件業", "3303": "水泥工業"})
    return out | {"fetched": "2026-12-23 18:00"}


def watch(empty: bool) -> dict:
    return {"date": "2026-12-23", "rows": [] if empty else [
        {"code": str(1101 + i), "symbol": f"{1101 + i}.TW", "name": f"追蹤股票{i}", "category": ["半導體", "光通訊"][i % 2], "market": "台股個股", "currency": "TWD", "mine": i == 0,
         "price": 50 + i, "date": "2026-12-22" if i == 3 else "2026-12-23", "day_pct": (i % 7 - 3) / 100, "action": ["BUY", "WATCH", "SKIP"][i % 3], "score": 80 - i, "entry": None, "stop": None, "target": None,
         "signals": "均線多頭", "note": "大盤跌破月線，自動降為 WATCH / 昨晚夜盤逆風 -0.9%，留意開盤承壓、成交量放大"} for i in range(40)]}


def news(empty: bool) -> dict:
    return {"ok": "2026-12-23 18:00", "state": "ok", "items": [] if empty else [
        {"date": "2026-12-23", "time": f"{17 - i // 6}:{i % 6}0", "code": str(1101 + i), "name": "甲", "mine": i % 2 == 0, "tag": "留意" if i % 5 == 0 else None,
         "subject": "公告本公司董事會決議辦理現金增資發行普通股相關事宜" * (1 + i % 2), "text": "內文 " * 60} for i in range(36)]}


def deep_one(i: int, etf: bool = False) -> dict:
    who = lambda k: {"day": k, "d5": k * 5, "d20": k * 211, "streak": 7 if k > 0 else -6, "run": k * 7}
    return {"inst": {"date": "2026-12-22", "days": 20, "daily": [[d.isoformat(), (j * 7 + i) % 11 * 900 - 4500] for j, d in enumerate(DAYS[-20:])], "foreign": who(-1446 - i),
                     "trust": who(643), "dealer": who(12), "total": {"day": -791, "d5": -29706, "d20": 162781}},
            "margin": {"date": "2026-12-22", "balance": 8874, "d5": -436, "d5_pct": -.047, "short": 599, "ratio": .067},
            "holders": {"date": "2026-12-18", "big400": 79.8, "big1000": 74.1, "holders": 1198890, "weeks": 4, "from": "2026-11-27", "week": -.04, "since": -1.2, "people": -387},
            "value": None if etf else {"date": "2026-12-22", "per": None if i == 1 else 23.5, "pbr": 5.36, "yield": 2.2, "rank": None if i == 1 else .63},
            "revenue": None if etf else {"month": "2026-11", "value": 22004825000, "yoy": .545, "yoy3": -.12, "high": True, "bars": [[f"{j}", 100 + j * 9] for j in range(12)]},
            "failed": ["融資融券"] if i == 2 else [],
            "notes": [] if etf else [{"text": "外資連賣 7 天，共 44,614 張", "warn": True}, {"text": "近 5 日股價跌 6.0%，融資卻增加 6.6%：有人借錢往下接，再跌容易有賣壓", "warn": True},
                                     {"text": "11 月營收是近 12 個月最高", "warn": False}]}


def deep(empty: bool) -> dict:
    return {"items": {} if empty else {s.split(".")[0]: deep_one(i, s.startswith("00")) for i, (s, _) in enumerate(TW)}}


def strategy(empty: bool) -> dict:
    picks = [{"code": str(1101 + i), "name": f"股票{i}", "mine": i == 1} for i in range(20)]
    return {"start": "2026-12-01", "last": "2026-12-23", "picked": "2026-12", "items": [] if empty else [
        {"name": n, **x, "ret": .03 - i / 50, "picks": picks if n in rotation.RULES else []} for i, (n, x) in enumerate(rotation.INFO.items())]}


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, body, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", f"{kind}; charset=utf-8")
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode())

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path.startswith("/mode/"):
            MODE["now"] = path[6:]
            return self.reply(200, {"mode": MODE["now"]})
        if path == "/":
            return self.reply(200, (ROOT / "assets" / "dashboard.html").read_bytes().replace(b"__PAGE__", b"12/23 18:00:00"), "text/html")
        mode, empty = MODE["now"], MODE["now"] == "empty"
        if mode == "slow":
            time.sleep(1.5)
        if path.startswith("/api/") and mode == "fail":
            return self.reply(503, {"error": "測試用的失敗"})
        make = {"/api/data": lambda: data(empty) | {"refreshing": mode == "stale", "version": {"page": "new" if mode == "newpage" else "12/23 18:00:00", "stale": False}},
                "/api/watch": lambda: watch(empty), "/api/news": lambda: news(empty), "/api/deep": lambda: deep(empty), "/api/strategy": lambda: strategy(empty),
                "/api/live": lambda: {"AAAA": {"phase": "盤中", "price": 130, "base": 125, "pct": .04, "at": "12/23 23:00"},
                                      "BBB": {"phase": "盤中", "price": 430, "base": 432, "pct": -.005, "at": "12/23 23:00"}}}.get(path)
        if path.startswith("/api/stock/"):
            make = lambda: {"spark": [1, 2, 1, 3, 4], "m1": .1, "m3": -.1, "ma20": .02, "ma60": -.03, "high": -.2} | ({"deep": deep_one(0)} if path[11:12].isdigit() else {})
        return self.reply(200, make()) if make else self.reply(404, {})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

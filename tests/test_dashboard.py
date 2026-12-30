import threading
from datetime import date
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

import pytest

import dashboard as server
from stock_strategies import dashboard as db

H = {"updated": "2026-12-22", "dca": [{"name": "0050", "amount": 3000, "currency": "TWD", "days": [7, 28, 31]}],
     "positions": [{"account": "A", "symbol": "1.TW", "name": "甲", "shares": 1000, "cost": 80, "currency": "TWD", "loan": 30000, "group": "融資"},
                   {"account": "B", "symbol": "X", "name": "X", "shares": 10, "cost": 100, "currency": "USD", "group": "美股"}]}
CLOSES = {"1.TW": [("2026-12-18", 90.0), ("2026-12-21", 100.0)], "X": [("2026-12-18", 100.0), ("2026-12-21", 110.0)],
          "TWD=X": [("2026-12-18", 30.0), ("2026-12-21", 30.0)], "^TWII": [("2026-12-18", 100.0), ("2026-12-21", 110.0)]}
CFG = {"rules": [{"symbol": "1.TW", "name": "甲", "op": "below", "level": 50, "text": "a"},
                 {"symbol": "1.TW", "name": "甲", "op": "above", "level": 100, "text": "b"}],
       "margin": {"loan": 30000, "warn": 180, "collateral": {"1.TW": 1000}}}


def test_totals():
    d = db.build(H, CFG, {}, CLOSES, [], date(2026, 12, 22))
    assert d["net"] == 100000 + 33000 - 30000
    assert d["pnl"] == 20000 + 3000 and d["day"] == 10000 + 3000
    assert d["margin"]["ratio"] == pytest.approx(333.33, abs=.01)
    assert d["rules"][0]["text"] == "b" and d["rules"][0]["hit"] and not d["rules"][1]["hit"]
    assert d["backcast"] == [["2026-12-18", 90000], ["2026-12-21", 103000]]


def test_missing_price_is_reported_not_zeroed():
    closes = {k: v for k, v in CLOSES.items() if k != "X"}
    d = db.build(H, CFG, {}, closes, ["X"], date(2026, 12, 22))
    assert d["missing"] == ["X"] and d["positions"][1]["price"] is None and d["backcast"] == []


def test_patch_fills_missing_day_and_ignores_intraday():
    rows = [("2026-12-18", 90.0)]
    assert db.patch_tw(rows, "2026-12-22", 93.15, 90.7, False, "2026-12-21")[-1] == ("2026-12-21", 93.15)
    assert db.patch_tw(rows, "2026-12-22", 93.15, 90.7, True, "2026-12-21")[-1] == ("2026-12-22", 90.7)


def test_upcoming_crosses_year_and_skips_done():
    cfg = {"dates": [{"date": "2026-12-23", "text": "轉帳"}]}
    got = [x["date"] for x in db.upcoming(H, cfg, {}, date(2026, 12, 22))]
    assert got == ["2026-12-23", "2026-12-28", "2026-12-31", "2027-01-07"]
    assert db.upcoming({}, cfg, {"done": {"date|2026-12-23|轉帳": "x"}}, date(2026, 12, 22)) == []


def test_server_rejects_other_hosts(monkeypatch):
    monkeypatch.setattr(server, "get_data", lambda force=False: {"net": 1})
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        def status(host):
            c = HTTPConnection("127.0.0.1", s.server_port)
            c.request("GET", "/api/data", headers={"Host": host})
            return c.getresponse().status
        assert status("127.0.0.1:8796") == 200 and status("evil.example") == 403
    finally:
        s.shutdown()


def test_kind_splits_stock_and_etf():
    k = lambda s, c, **x: db.kind({"symbol": s, "currency": c, **x})
    assert [k("2330.TW", "TWD"), k("00981A.TW", "TWD"), k("0050.TW", "TWD", group="定期定額")] == ["台股個股", "台股ETF", "台股ETF"]
    assert [k("NVDA", "USD", group="美股個股"), k("QQQ", "USD", group="定期定額"), k("SMH", "USD", etf=True)] == ["美股個股", "美股ETF", "美股ETF"]


def test_cached_shows_last_content_while_refreshing(tmp_path):
    gate, calls = threading.Event(), []

    def make():
        calls.append(1)
        if len(calls) > 1:
            gate.wait(5)
        if len(calls) == 3:
            raise OSError("x")
        return {"n": len(calls)}
    f = tmp_path / "c.json"
    c = server.Cached(make, 300, "資料", f)
    assert c.get() == {"n": 1, "refreshing": False}                       # 沒有內容才等
    assert f.stat().st_mode & 0o777 == 0o600
    c.at = c.tried = 0
    assert c.get() == {"n": 1, "refreshing": True} and c.get()["refreshing"] and len(calls) == 2   # 不等、不重複抓
    gate.set()
    c.job.join()
    assert c.get() == {"n": 2, "refreshing": False}
    c.at = c.tried = 0
    c.get()
    c.job.join()
    assert c.get()["n"] == 2 and "更新失敗" in c.get()["error"]            # 失敗保留內容並說明
    assert server.Cached(make, 300, "資料", f).data == {"n": 2}            # 重開後先用上次的


def test_intraday_quote_uses_last_official_change(monkeypatch):
    from stock_strategies import etf_info
    monkeypatch.setattr(db, "fetch_mis", lambda s: {"1101": {"day": "9999-12-31", "prev": 50.0, "last": None}})
    monkeypatch.setattr(db, "trading_day_before", lambda d: "2026-12-23" if d.isoformat() != "2026-12-23" else "2026-12-22")
    monkeypatch.setattr(db, "official", lambda d: {"1101": {"close": {"2026-12-23": 50.0, "2026-12-22": 40.0}[d]}})
    assert etf_info.fetch_quotes(["1101"])["1101"] == {"price": 50.0, "day_pct": 0.25, "date": "2026-12-23"}


def test_manifest_icons_exist_with_declared_size():
    for i in server.MANIFEST["icons"]:
        png = (server.PAGE.parent / i["src"][1:]).read_bytes()
        size = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
        assert i["src"] in server.ICONS and i["sizes"] == "%dx%d" % size


def test_service_restarts_itself_only_with_working_code(monkeypatch):
    ok = type("R", (), {"returncode": 0})
    monkeypatch.setattr(server.subprocess, "run", lambda *a, **k: ok)
    monkeypatch.setattr(server, "stamp", lambda f: "new")
    monkeypatch.setattr(server, "idle", lambda: 60)
    assert not server.ready_to_restart() and not server.version()["stale"]        # 還在改
    monkeypatch.setattr(server, "idle", lambda: 200)
    assert server.ready_to_restart() and not server.version()["stale"]
    ok.returncode = 1
    monkeypatch.setattr(server, "idle", lambda: 700)
    assert not server.ready_to_restart() and server.version()["stale"]            # 新程式有錯：用舊的並提示
    monkeypatch.setattr(server, "RUNNING", "new")
    ok.returncode = 0
    assert not server.ready_to_restart()

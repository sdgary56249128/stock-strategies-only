import json
from datetime import date, datetime

import pytest

from holdings_edit import apply
from stock_strategies import exposure, flags, ledger
from stock_strategies.asset_report import format_report
from tests.test_dashboard import CFG, CLOSES, H, db

HOLD = {"positions": [{"account": "A", "symbol": "1101.TW", "name": "甲", "shares": 1000, "cost": 50, "currency": "TWD", "loan": 0},
                      {"account": "A", "symbol": "1101.TW", "name": "甲", "shares": 500, "cost": 60, "currency": "TWD", "loan": 0},
                      {"account": "B", "symbol": "AAA", "name": "A", "shares": 10, "cost": 5, "currency": "USD", "loan": 0}]}


def test_dividend_uses_shares_before_ex_date_and_is_recorded_once(monkeypatch):
    ledger.write(ledger.DIR / "holdings.json", HOLD)
    ledger.backup(datetime(2027, 1, 4, 9))
    now = json.loads(json.dumps(HOLD))
    now["positions"][0]["shares"] = 9000                                     # 除息日當天才買的不算
    monkeypatch.setattr(ledger, "twse_dividends", lambda a, b: [("2027-01-05", "1101", 2.0, "息"), ("2026-12-24", "1101", 9.0, "息")])
    monkeypatch.setattr(ledger, "yahoo_dividends", lambda s: [("2027-01-05", 1.0)])
    assert ledger.sync_dividends(now, 30, "2027-01-06") == 2 and ledger.sync_dividends(now, 30, "2027-01-06") == 0
    d = {r["symbol"]: r for r in ledger.load(ledger.DIVS)}
    assert d["1101.TW"]["amount"] == 3000 and d["AAA"]["amount"] == pytest.approx(10 * 30 * .7)
    assert ledger.DIVS.stat().st_mode & 0o777 == 0o600


def test_stock_dividend_is_not_counted_as_cash(monkeypatch):
    monkeypatch.setattr(ledger, "twse_dividends", lambda a, b: [("2027-01-05", "1101", 5.0, "權")])
    monkeypatch.setattr(ledger, "yahoo_dividends", lambda s: [])
    ledger.sync_dividends(HOLD, 30, "2027-01-06")
    assert ledger.load(ledger.DIVS)[0]["amount"] == 0 and ledger.load(ledger.DIVS)[0]["kind"] == "權"


def test_backup_keeps_first_copy_and_every_edit():
    ledger.write(ledger.DIR / "holdings.json", {"n": 1})
    ledger.backup(datetime(2027, 1, 4, 9))
    ledger.write(ledger.DIR / "holdings.json", {"n": 2})
    to = ledger.backup(datetime(2027, 1, 4, 17))
    ledger.backup(datetime(2027, 1, 4, 18, 30, 5), before_edit=True)
    assert json.loads((to / "holdings.json").read_text()) == {"n": 1} and json.loads((to / "holdings-183005.json").read_text()) == {"n": 2}


def test_failed_dividend_fetch_is_retried(monkeypatch):
    calls = []

    def boom(*a):
        calls.append(1)
        raise TimeoutError
    monkeypatch.setattr(ledger, "twse_dividends", boom)
    for _ in range(2):
        ledger.daily(datetime(2027, 1, 4, 10), HOLD, 30)
    assert len(calls) == 2
    monkeypatch.setattr(ledger, "sync_dividends", lambda *a: calls.append(1))
    for _ in range(2):
        ledger.daily(datetime(2027, 1, 4, 10), HOLD, 30)
    assert len(calls) == 3


def test_return_excludes_new_money_and_adds_dividends():
    t = {"trades": [{"date": "2027-01-02", "flow": 1000, "op": "buy"}, {"date": "2027-01-03", "flow": -500, "op": "sell", "realized": 80}], "years": {}}
    s = ledger.summary(10800, {"2027-01-01": 10000}, t, [{"ex": "2027-01-03", "amount": 200, "currency": "TWD"}], "2027-01-05")
    assert s["gain"] == 500 and s["realized_year"] == 80 and s["dividend_year"] == 200 and s["irr"] is None and s["year_known"]
    y = ledger.summary(11000, {"2026-01-01": 10000}, {}, [], "2027-01-01")
    assert y["irr"] == pytest.approx(.1, abs=1e-4)
    assert not ledger.summary(1, {"2026-12-22": 1}, {}, [], "2026-12-24")["year_known"]


def test_trade_log_and_fee():
    h, log = json.loads(json.dumps(HOLD)), []
    h["positions"].pop(1)
    apply(h, "sell", "A", "1101.TW", 400, 60, 1, fee=100, today="2027-01-05", log=log)
    assert log[0]["realized"] == 400 * 10 - 100 and log[0]["flow"] == -(400 * 60 - 100) and h["flow"] == log[0]["flow"]


def test_daily_report_adds_dividend_back():
    d = db.build(H, CFG, {}, CLOSES, [], date(2026, 12, 22))
    last = {"net": d["net"] + 500, "tw_date": "2026-12-18", "us_date": "2026-12-18", "flow": 0}
    text = format_report("daily", H, CLOSES, d, last, date(2026, 12, 22), [{"ex": "2026-12-21", "amount": 500, "currency": "TWD"}])
    assert "今日漲跌 0 元（+0.00%）" in text and "含除息股利 500 元" in text


def test_ex_dividend_reference_price_does_not_rewrite_yesterday(monkeypatch):
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 5, 14, tzinfo=tz)
    monkeypatch.setattr(db, "datetime", Now)
    monkeypatch.setattr(db, "fetch_closes", lambda s: [("2027-01-03", 99.0), ("2027-01-04", 100.0)])
    monkeypatch.setattr(db, "index_rows", lambda d: [("2027-01-04", 1.0), ("2027-01-05", 1.0)])
    monkeypatch.setattr(db, "fetch_mis", lambda s: {"1101": {"day": "2027-01-05", "prev": 95.0, "last": 96.0}})
    monkeypatch.setattr(db, "official", lambda d: {"1101": {"close": 100.0}})
    closes, _ = db.fetch_prices(["1101.TW"])
    assert closes["1101.TW"][-2:] == [("2027-01-04", 100.0), ("2027-01-05", 96.0)]


def test_margin_room_and_stress():
    m = db.margin_view({"loan": 1000, "warn": 180, "collateral": {"X": 10}}, {"X": [("d", 240.0)]})
    assert m["ratio"] == 240 and dict(map(tuple, m["room"]))[120] == pytest.approx(.5) and m["stress"][1] == [.2, pytest.approx(192)]


def test_look_through_merges_etf_adr_and_leverage():
    pos = [{"code": c, "name": n, "kind": k, "value": v, "price": 1} for c, n, k, v in
           [("2330", "台積電", "台股個股", 100), ("TSM", "台積電 ADR", "美股個股", 100), ("0050", "元大台灣50", "台股ETF", 200),
            ("00631L", "正2", "台股ETF", 100), ("VOO", "標普 500", "美股ETF", 500)]]
    e = exposure.look_through(pos, [{"fund": "0050", "holdings": [{"code": "2330", "name": "台積電", "weight": 50.0}, {"code": "2881", "name": "富邦金", "weight": 10.0}]}],
                              {"2330": "半導體業", "2881": "金融保險"})
    assert e["top"][0]["code"] == "2330" and e["top"][0]["share"] == pytest.approx((100 + 100 + 100 + 100) / 1000)
    assert e["elec"] == pytest.approx(.4) and e["exposure"] == 1100 and e["unknown"] == [{"name": "標普 500", "share": .5}]


def test_flags_parse_and_filter():
    rows = flags.parse([{"Code": "1101", "Name": "甲", "Date": "1151222", "ReasonsOfDisposition": "連續三次", "DispositionPeriod": "115/12/23～115/12/30",
                         "Detail": "（約每五分鐘撮合一次）"}], [{"Code": "", "Name": "", "Date": "", "TradingInfoForAttention": ""}],
                       [{"Code": "2202", "Name": "乙", "RecentlyMetAttentionSecuritiesCriteria": "連續二次"}],
                       [{"SecuritiesCompanyCode": "3303", "CompanyName": "丙", "Date": "1151201", "DispositionPeriod": "1151202~1151209",
                         "DispositionReasons": "x", "DisposalCondition": ""}], [])
    got = flags.mine(rows, {"1101", "2202", "3303"}, "2026-12-24")
    assert [(r["code"], r["kind"]) for r in got] == [("1101", "處置"), ("2202", "接近處置")] and "約每 五 分鐘" in got[0]["text"]      # 結束的不列


def test_flags_failure_is_not_shown_as_none(monkeypatch):
    def boom():
        raise TimeoutError
    monkeypatch.setattr(flags, "fetch", boom)
    assert flags.safe({"1101"}, "2026-12-24") == {"items": [], "error": True}

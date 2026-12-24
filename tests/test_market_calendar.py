import json
from datetime import date

from stock_strategies import market_calendar as mc

CAL = json.loads(mc.FILE.read_text(encoding="utf-8"))
ROWS = mc.build(CAL, date(2026, 12, 22), {"0050": "元大台灣50", "NVDA": "輝達"}, [("2027-01-21", "0050", "除息"), ("2027-01-05", "9999", "除息")])
on = lambda title: [r["date"] for r in ROWS if r["title"] == title]


def test_settlement_moves_to_next_trading_day_on_holiday():
    d = on("台指期、選擇權結算")
    assert len(d) == 12 and d[:3] == ["2027-01-20", "2027-02-17", "2027-03-17"]
    assert "2027-09-16" in d and "2027-09-15" not in d          # 中秋節順延


def test_us_quarterly_expiry_moves_earlier_on_holiday():
    assert on("美股四巫日") == ["2027-03-19", "2027-06-17", "2027-09-17", "2027-12-17"]


def test_rebalance_uses_last_taiwan_trading_day_before_effective():
    assert on("MSCI 調整") == ["2027-02-26", "2027-05-27", "2027-08-31", "2027-11-30"]
    assert on("台灣 50 調整")[0] == "2027-03-19"
    # 用已知的 2026-06-18（6/19 休市、提前一天）驗證規則
    assert mc.shift(mc.nth(2026, 6, 4, 3), {date(2026, 6, 19)}, -1) == date(2026, 6, 18)


def test_us_events_are_taipei_time():
    fed = [r for r in ROWS if r["title"] == "Fed 利率決議"]
    assert (fed[0]["date"], fed[0]["note"]) == ("2027-01-28", "凌晨 03:00 公布")
    assert (fed[2]["date"], fed[2]["note"]) == ("2027-04-29", "凌晨 02:00 公布")
    cpi = [r for r in ROWS if r["title"].startswith("美國 CPI")]
    assert cpi[0]["note"] == "21:30 公布" and cpi[3]["note"] == "20:30 公布"


def test_official_ex_dividend_replaces_estimate_and_only_known_stocks():
    assert [r["date"] for r in ROWS if "除息" in r["title"]] == ["2027-01-21"]
    assert on("輝達財報") == ["2027-02-24"] and not on("特斯拉財報")


def test_ongoing_holiday_and_expiry_notice():
    r = mc.build(CAL, date(2027, 2, 5), {}, [])
    assert r[0]["title"] == "台股休市" and r[0]["end"] == "2027-02-10"
    assert any(x["title"] == "行事曆資料到期" for x in mc.build(CAL, date(2027, 11, 20), {}, []))

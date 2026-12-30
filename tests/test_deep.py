"""個股籌碼和基本面（數字都是編的）"""

from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from stock_strategies import deep

DAYS = [f"2026-12-{d:02d}" for d in (14, 15, 16, 17, 18, 21, 22, 23, 24, 28)]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(deep, "_cache", {})
    monkeypatch.setattr(deep, "_stop", {"until": 0.0})


def inst(foreign, trust):
    return [{"date": d, "name": n, "buy": max(v, 0) * 1000, "sell": max(-v, 0) * 1000}
            for d, f, t in zip(DAYS, foreign, trust) for n, v in (("Foreign_Investor", f), ("Investment_Trust", t), ("Dealer_self", 1), ("Dealer_Hedging", 1))]


def empty(**x):
    return dict.fromkeys(("inst", "margin", "holders", "revenue", "value")) | x


def test_institutional_sums_and_streak():
    i = deep.institutional(inst([5, 5, 5, 5, -1, -2, -3, -4, -5, -6], [0] * 9 + [10]))
    assert i["date"] == "2026-12-28" and i["foreign"] == {"day": -6, "d5": -20, "d20": -1, "streak": -6, "run": -21}
    assert i["trust"]["streak"] == 1 and i["dealer"]["d5"] == 10 and i["total"]["day"] == 6
    n = deep.notes(empty(inst=i), [])
    assert n[0] == {"key": "foreign", "text": "外資連賣 6 天，共 21 張", "warn": True}
    assert deep.notes(empty(inst=i), [], etf=True) == []


def test_price_and_margin_compare_the_same_days():
    rows = [{"date": d, "MarginPurchaseTodayBalance": 100 + k * 2, "ShortSaleTodayBalance": 5} for k, d in enumerate(DAYS)]
    c = deep.credit(rows)
    assert c["balance"] == 118 and c["d5"] == 10 and c["d5_pct"] == pytest.approx(118 / 108 - 1)
    closes = [100, 100, 99, 98, 97, 96, 95, 120]                    # 最後一天是 12/29，融資還沒公布
    assert deep.until(closes, "2026-12-29", "2026-12-28") == closes[:-1]
    assert "有人借錢往下接" in deep.notes(empty(margin=c), closes, "2026-12-29")[0]["text"]


def test_revenue_uses_same_month_last_year_and_needs_no_gap():
    rows = [{"revenue_year": y, "revenue_month": m, "revenue": 100 if y == 2025 else 130 + m} for y in (2025, 2026) for m in range(1, 13) if (y, m) <= (2026, 11)]
    r = deep.revenue(rows)
    assert r["month"] == "2026-11" and r["yoy"] == pytest.approx(.41) and r["yoy3"] == pytest.approx(.40) and r["high"] and len(r["bars"]) == 12
    hole = deep.revenue([x for x in rows if (x["revenue_year"], x["revenue_month"]) != (2025, 10)])
    assert hole["yoy3"] is None and hole["yoy"] == pytest.approx(.41)


def test_valuation_rank_and_loss():
    rows = [{"date": f"d{i:04d}", "PER": 10 + i, "PBR": 1, "dividend_yield": 2} for i in range(300)]
    assert deep.valuation(rows)["rank"] == 1 and deep.valuation(rows[:50])["rank"] is None
    loss = deep.valuation(rows + [{"date": "d9999", "PER": 0, "PBR": 1, "dividend_yield": 0}])
    assert loss["per"] is None and deep.notes(empty(value=loss), [])[0]["warn"]


def test_failure_is_not_shown_as_no_data(monkeypatch):
    def boom(*a):
        raise deep.requests.Timeout
    monkeypatch.setattr(deep, "fetch", boom)
    monkeypatch.setattr(deep, "big_holders", lambda c: None)
    x = deep.view("1101", [])
    assert x["failed"] == ["三大法人", "融資融券", "本益比", "月營收"] and x["inst"] is None
    assert deep.view("0099", [])["failed"] == ["三大法人", "融資融券"]          # ETF 本來就沒有營收和本益比
    with pytest.raises(RuntimeError):
        deep.collect([{"code": "1101", "currency": "TWD"}])


def test_old_rows_are_kept_when_refresh_fails(monkeypatch):
    deep._cache[("inst", "1101")] = (0.0, inst([1] * 10, [1] * 10))
    monkeypatch.setattr(deep, "fetch", lambda *a: (_ for _ in ()).throw(deep.requests.Timeout))
    assert deep.rows_of("inst", "1101")[-1]["date"] == "2026-12-28"


@pytest.mark.parametrize("status, hours", [(402, 1), (403, 10), (429, 10)])
def test_refusal_stops_asking(monkeypatch, status, hours):
    calls = []
    monkeypatch.setattr(deep, "clock", lambda: datetime(2026, 12, 28, 14, 0, tzinfo=deep.ZoneInfo("Asia/Taipei")))
    monkeypatch.setattr(deep.requests, "get", lambda *a, **k: calls.append(1) or NS(status_code=status))
    now = datetime(2026, 12, 28, 14, 0, tzinfo=deep.ZoneInfo("Asia/Taipei")).timestamp()
    monkeypatch.setattr(deep.time, "time", lambda: now)
    for _ in range(3):
        with pytest.raises(deep.Paused):
            deep.fetch("inst", "1101")
    assert len(calls) == 1 and deep._stop["until"] == now + hours * 3600


def test_only_taiwan_codes_are_sent(monkeypatch):
    seen = []
    monkeypatch.setattr(deep, "view", lambda c, *a: seen.append(c) or {"failed": []})
    deep.collect([{"code": "1101", "currency": "TWD"}, {"code": "AAAA", "currency": "USD"}, {"code": "1101", "currency": "TWD"}])
    assert seen == ["1101"]

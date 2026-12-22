from datetime import date

import pytest

import asset_report as entry
from holdings_edit import apply
from stock_strategies import asset_report as ar
from stock_strategies import dashboard as db
from tests.test_dashboard import CFG, CLOSES, H

TODAY = date(2026, 12, 22)


def data():
    return db.build(H, CFG, {}, CLOSES, [], TODAY)


def test_first_daily_uses_previous_close():
    text = ar.format_report("daily", H, CLOSES, data(), ar.baseline("daily", H, CLOSES, data(), TODAY), TODAY)
    assert "今日漲跌 ▲ +1.3 萬（+14.44%）" in text and "台股 ▲ +1.0 萬" in text and "甲 +11.1%　+10,000 元" in text


def test_new_money_is_not_counted_as_gain():
    last = {**ar.snapshot(H, data()), "net": 90000, "tw_date": "2026-12-18", "us_date": "2026-12-18", "flow": 0}
    text = ar.format_report("daily", {**H, "flow": 5000}, CLOSES, data(), last, TODAY)
    assert "今日漲跌 ▲ +8,000 元" in text and "新投入 0.5 萬" in text


def test_weekly_first_baseline_is_last_friday():
    b = ar.baseline("weekly", H, CLOSES, data(), date(2026, 12, 26))
    assert b["tw_date"] == "2026-12-18" and b["net"] == 90000


def test_same_close_is_not_sent_twice(monkeypatch, tmp_path):
    f, sent = tmp_path / "r.json", []
    monkeypatch.setattr(ar, "REPORT_FILE", f)
    monkeypatch.setattr(entry, "REPORT_FILE", f)
    monkeypatch.setattr(entry, "gather", lambda: (H, CLOSES, data()))
    monkeypatch.setattr(entry, "send_telegram", sent.append)
    monkeypatch.setattr("sys.argv", ["x", "daily"])
    assert entry.main() == 0 and entry.main() == 0 and len(sent) == 1
    monkeypatch.setattr("sys.argv", ["x", "weekly"])
    assert entry.main() == 0 and len(sent) == 2


def book():
    return {"flow": 0, "positions": [
        {"account": "A", "symbol": "1.TW", "name": "甲", "shares": 100, "cost": 50, "currency": "TWD", "loan": 0, "group": "g"},
        {"account": "A", "symbol": "1.TW", "name": "甲", "shares": 2000, "cost": 100, "currency": "TWD", "loan": 120000, "group": "融資"}]}


def test_edit_buy_sell_and_margin():
    h = book()
    apply(h, "buy", "A", "1.TW", 100, 70, 1)
    assert h["positions"][0]["shares"] == 200 and h["positions"][0]["cost"] == 60 and h["flow"] == 7000
    apply(h, "sell", "A", "1.TW", 1000, 90, 1, margin=True)
    assert h["positions"][1]["loan"] == 60000 and h["flow"] == 7000 - 30000
    apply(h, "sell", "A", "1.TW", 200, 80, 1)
    assert len(h["positions"]) == 1
    with pytest.raises(ValueError):
        apply(h, "sell", "A", "1.TW", 5000, 80, 1, margin=True)


def test_edit_set_and_unknown_position():
    h = book()
    apply(h, "set", "A", "1.TW", 110, 51, 1)
    assert h["flow"] == pytest.approx(610)
    with pytest.raises(ValueError):
        apply(h, "buy", "A", "2.TW", 1, 1, 1)


def test_dca_pending():
    assert db.dca_pending({**H, "updated": "2026-12-22"}, date(2026, 12, 28)) == 0
    assert db.dca_pending({**H, "updated": "2026-12-22"}, date(2026, 12, 29)) == 1


def test_monthly_baseline_and_label():
    today = date(2027, 1, 1)
    b = ar.baseline("monthly", H, CLOSES, data(), today)
    assert b["tw_date"] == "2026-11-30"
    text = ar.format_report("monthly", H, CLOSES, data(), b, today)
    assert "每月資產" in text and "12 月漲跌" in text and "第一次月報" in text and "接近提醒" not in text

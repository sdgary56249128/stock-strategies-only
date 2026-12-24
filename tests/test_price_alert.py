from datetime import date, datetime, timezone

import pytest
import requests

from stock_strategies import notify
from stock_strategies.price_alert import check, drop_unclosed, step

RULE = {"symbol": "X", "name": "測試", "op": "below", "level": 100, "text": "出場"}


def closes(*v):
    return [(f"2026-12-{i + 1:02d}", float(x)) for i, x in enumerate(v)]


def test_fires_once_and_rearms_after_one_percent():
    cfg, st, seen = {"rules": [RULE]}, {}, []
    for p in (101, 99, 98, 100.5, 99, 101.5, 99):
        lines, st = check(cfg, st, {"X": closes(p)}, date(2026, 12, 22))
        seen.append(len(lines))
    assert seen == [0, 1, 0, 0, 0, 0, 1]


def test_above_and_moving_average():
    assert step("above", 100, 100, False) == (True, True)
    cfg = {"rules": [{**RULE, "level": "ma20"}]}
    lines, _ = check(cfg, {}, {"X": closes(*[100] * 19, 90)}, date(2026, 12, 22))
    assert "跌破月線 99.50" in lines[0]


def test_missing_price_keeps_state():
    st = {"fired": {"X|below|100": True}, "done": {}}
    lines, new = check({"rules": [RULE]}, st, {}, date(2026, 12, 22))
    assert not lines and new == st


def test_margin_ratio():
    cfg = {"margin": {"loan": 1000, "warn": 180, "collateral": {"X": 10}}}
    assert not check(cfg, {}, {"X": closes(200)}, date(2026, 12, 22))[0]
    assert "170%" in check(cfg, {}, {"X": closes(170)}, date(2026, 12, 22))[0][0]


def test_monthly_and_dates_catch_up_once():
    cfg = {"monthly": [{"day": 25, "start": "2027-01-01", "text": "轉帳"}], "dates": [{"date": "2026-12-24", "text": "先轉"}]}
    assert len(check(cfg, {}, {}, date(2026, 12, 23))[0]) == 0
    lines, st = check(cfg, {}, {}, date(2026, 12, 26))
    assert lines == ["🗓 先轉"]
    lines, st = check(cfg, st, {}, date(2027, 1, 27))
    assert lines == ["💰 轉帳"]
    assert not check(cfg, st, {}, date(2027, 1, 28))[0]
    assert check(cfg, st, {}, date(2027, 2, 25))[0]


class _R:
    def __init__(self, code):
        self.status_code, self.ok, self.text = code, code == 200, "err"


def _patch(monkeypatch, results):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "SECRET")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    calls = []

    def post(url, **kw):
        calls.append(1)
        x = results[len(calls) - 1]
        if isinstance(x, Exception):
            raise x
        return _R(x)

    monkeypatch.setattr(notify.requests, "post", post)
    return calls


def test_telegram_retries_then_succeeds(monkeypatch):
    calls = _patch(monkeypatch, [requests.ConnectionError("reset"), 502, 200])
    notify.send_telegram("x", wait=0)
    assert len(calls) == 3


def test_telegram_gives_up_without_leaking_token(monkeypatch):
    _patch(monkeypatch, [requests.ConnectionError("https://x/botSECRET/")] * 3)
    with pytest.raises(RuntimeError) as e:
        notify.send_telegram("x", wait=0)
    assert "SECRET" not in str(e.value)


def test_telegram_bad_request_not_retried(monkeypatch):
    calls = _patch(monkeypatch, [400])
    notify.send_telegram("x", wait=0)
    assert len(calls) == 1


def test_drop_unclosed_bar():
    rows = [("2026-12-21", 1.0), ("2026-12-22", 2.0)]
    now = datetime(2026, 12, 22, 10, tzinfo=timezone.utc)
    assert drop_unclosed(rows, now, now.timestamp() + 60) == rows[:1]
    assert drop_unclosed(rows, now, now.timestamp() - 600) == rows


def test_blank_last_bar_uses_official_close():
    from datetime import timezone
    from stock_strategies.price_alert import add_latest
    meta = {"regularMarketPrice": 134.93, "regularMarketTime": datetime(2026, 12, 22, 16, tzinfo=timezone.utc).timestamp()}
    assert add_latest({"2026-12-21": 141.44}, meta, timezone.utc)["2026-12-22"] == 134.93
    assert add_latest({"2026-12-22": 1.0}, meta, timezone.utc) == {"2026-12-22": 1.0}


def test_price_before_closing_auction_is_not_a_close():
    from datetime import datetime, timedelta, timezone
    tz = timezone(timedelta(hours=8))
    end = datetime(2026, 12, 24, 13, 30, tzinfo=tz).timestamp()
    rows = [("2026-12-23", 1135.0), ("2026-12-24", 1195.0)]
    from stock_strategies.price_alert import drop_unclosed
    assert drop_unclosed(rows, datetime(2026, 12, 24, 13, 34, tzinfo=tz), end) == rows[:1]
    assert drop_unclosed(rows, datetime(2026, 12, 24, 13, 36, tzinfo=tz), end) == rows

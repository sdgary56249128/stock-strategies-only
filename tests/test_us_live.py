from datetime import datetime, timedelta, timezone

from stock_strategies.us_live import parse

ET = timezone(timedelta(hours=-5))
ts = lambda d, h, m: int(datetime(2026, 12, d, h, m, tzinfo=ET).timestamp())


def result(t, price, reg_day=22, reg_price=95.0, end=(16, 0)):
    return {"meta": {"gmtoffset": -18000, "regularMarketPrice": reg_price,
                     "currentTradingPeriod": {"regular": {"start": ts(reg_day, 9, 30), "end": ts(reg_day, *end)}}},
            "timestamp": [t - 60, t, t + 60], "indicators": {"quote": [{"close": [1.0, price, None]}]}}


def test_pre_and_regular_compare_with_previous_close():
    pre = parse(result(ts(22, 8, 0), 98.0), 100.0, "2026-12-21")
    assert pre["phase"] == "盤前" and round(pre["pct"], 4) == -0.02 and pre["at"] == "12/22 21:00"
    reg = parse(result(ts(22, 9, 30), 103.0), 100.0, "2026-12-21")
    assert reg["phase"] == "盤中" and round(reg["pct"], 4) == 0.03


def test_post_compares_with_todays_close_even_if_cached_close_is_old():
    for close, day in ((100.0, "2026-12-21"), (95.0, "2026-12-22")):
        post = parse(result(ts(22, 17, 0), 96.9), close, day)
        assert post["phase"] == "盤後" and round(post["pct"], 4) == 0.02


def test_early_close_and_next_day_period():
    assert parse(result(ts(24, 14, 0), 95.0, 24, end=(13, 0)), 100.0, "2026-12-23")["phase"] == "盤後"
    # 收盤後 Yahoo 的時段已換成隔天
    assert parse(result(ts(22, 17, 0), 95.0, 23), 95.0, "2026-12-22")["phase"] == "盤後"


def test_no_guess_without_base_or_bars():
    assert parse(result(ts(22, 10, 0), 95.0), 95.0, "2026-12-22") is None
    r = result(ts(22, 10, 0), 95.0)
    r["indicators"]["quote"][0]["close"] = [None] * 3
    assert parse(r, 100.0, "2026-12-21") is None

import numpy as np
import pandas as pd

from .config import CONFIG
from .indicators import tech_score_at


def fixed_exit(
    prices: pd.DataFrame, entry: float, target: float, stop: float, hold_days: int,
) -> tuple[int, float] | None:
    """Return the exit offset and price, with the entry session at offset zero."""
    stop_price = round(entry * (1 - stop), 10)
    target_price = round(entry * (1 + target), 10)
    window = prices.iloc[:hold_days]
    for offset, (opening, high, low) in enumerate(
        window[["open", "high", "low"]].itertuples(index=False, name=None)
    ):
        if opening <= stop_price or opening >= target_price:
            return offset, float(opening)
        if low <= stop_price:
            return offset, stop_price
        if high >= target_price:
            return offset, target_price
    if len(window) == hold_days:
        return hold_days - 1, float(window.iloc[-1]["close"])
    return None


def backtest(df: pd.DataFrame, params: dict | None = None) -> dict:
    """對歷史所有技術分達門檻的日子做持有 N 日結算。

    訊號日為第 i 天收盤產生，實際進場為第 i+1 天開盤（符合可執行性）。

    params (扁平 dict) 可覆寫：
      - hold_days
      - min_tech_score_for_signal
      - target_return / stop_loss
      - use_ma_alignment / use_bollinger_bounce / use_kd_golden_cross / use_macd_bullish
    沒給就退回到舊 CONFIG。
    """
    if params is None:
        params = {}
    hold_days = int(params.get("hold_days", CONFIG["hold_days"]))
    min_score = int(params.get("min_tech_score_for_signal", CONFIG["min_tech_score_for_signal"]))
    target = float(params.get("target_return", CONFIG["target_return"]))
    stop = float(params.get("stop_loss", CONFIG["stop_loss"]))

    indices = []
    for i in range(60, len(df) - hold_days):
        if tech_score_at(df.iloc[i], params)["score"] >= min_score:
            indices.append(i)

    if not indices:
        return {"winrate": None, "samples": 0, "avg_return": None}

    wins = losses = 0
    returns = []
    for idx in indices:
        next_day = df.iloc[idx + 1]
        entry = next_day.get("open")
        if entry is None or pd.isna(entry) or entry <= 0:
            continue

        window = df.iloc[idx + 1 : idx + 1 + hold_days]
        outcome = fixed_exit(window, entry, target, stop, hold_days)
        if outcome is None:
            continue
        _, exit_price = outcome
        trade_return = exit_price / entry - 1
        returns.append(trade_return)
        if trade_return > 0:
            wins += 1
        else:
            losses += 1

    total = wins + losses
    if total == 0:
        return {"winrate": None, "samples": 0}

    return {
        "winrate": round(wins / total, 3),
        "samples": total,
        "avg_return": round(float(np.mean(returns)), 4),
    }

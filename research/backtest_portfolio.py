"""Offline portfolio replay. Run with `python -m research.backtest_portfolio`."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

from stock_strategies.backtest import fixed_exit
from stock_strategies.config import CONFIG
from stock_strategies.indicators import add_indicators, tech_score_at
from stock_strategies.performance_atr import COST, MULT

PRICE_DIR = Path(__file__).resolve().parent / "data" / "TaiwanStockPrice"
PRICE_COLUMNS = ["open", "high", "low", "close"]
CACHE_PREFIX = "TaiwanStockPrice__"


@dataclass(frozen=True)
class Signal:
    stock_id: str
    score: float
    samples: int | None = None


@dataclass(frozen=True)
class Rules:
    exit_rule: str
    max_positions: int | None = None
    max_exposure: float = 1.0
    max_per_category: int | None = None
    min_samples: int | None = None


@dataclass
class Position:
    shares: float
    category: str
    exit_day: pd.Timestamp | None
    exit_price: float | None


def read_prices(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise ValueError(f"缺少本機行情 {path}")
    df = pd.read_parquet(path).rename(columns={"max": "high", "min": "low"})
    df = df.set_index(pd.to_datetime(df.pop("date"), errors="raise").dt.normalize())
    df = df[PRICE_COLUMNS].apply(pd.to_numeric, errors="coerce")
    df = df[df.gt(0).all(axis=1) & df.lt(float("inf")).all(axis=1)]
    return df[~df.index.duplicated(keep="last")].sort_index()


def load_symbol(price_dir: Path, cache: Path | None, stock_id: str) -> pd.DataFrame:
    snapshot = price_dir / f"{stock_id}.parquet"
    cached = cache / f"{CACHE_PREFIX}{stock_id}.parquet" if cache else None
    if cached is None or not cached.exists():
        return read_prices(snapshot)
    recent = read_prices(cached)
    if not snapshot.exists():
        return recent
    combined = pd.concat([read_prices(snapshot), recent])
    return combined[~combined.index.duplicated(keep="last")].sort_index()


def load_signals(path: Path, *, require_samples: bool = False) -> pd.DataFrame:
    raw = pd.read_csv(path, dtype={"stock_id": str}, encoding="utf-8-sig", keep_default_na=False)
    required = {"date", "stock_id", "action", "signal_score"}
    if require_samples:
        required.add("samples")
    if missing := required.difference(raw.columns):
        raise ValueError(f"Signals 匯出缺少欄位 {', '.join(sorted(missing))}")
    buys = raw.loc[raw["action"].str.strip().str.upper().eq("BUY")].copy()
    buys["stock_id"] = buys["stock_id"].str.strip()
    if not buys["stock_id"].str.fullmatch(r"[0-9A-Za-z]+").all():
        raise ValueError("Signals 含無效的 BUY 股票代號")
    buys["date"] = pd.to_datetime(buys["date"], format="%Y-%m-%d", errors="raise")
    buys["signal_score"] = pd.to_numeric(buys["signal_score"], errors="raise")
    if not buys["signal_score"].between(0, 100).all():
        raise ValueError("Signals 的 BUY 分數須介於 0 與 100")
    if require_samples:
        samples = pd.to_numeric(buys["samples"], errors="raise")
        if not (samples.ge(0) & samples.mod(1).eq(0)).all():
            raise ValueError("Signals 的 samples 須為非負整數")
        buys["samples"] = samples.astype(int)
    else:
        buys = buys.drop(columns=["samples"], errors="ignore")
    return buys.drop_duplicates(["date", "stock_id"], keep="last")


def proxy_signals(
    prices: dict[str, pd.DataFrame], index: pd.Series, start: pd.Timestamp, end: pd.Timestamp,
) -> pd.DataFrame:
    bullish = index[index.gt(index.rolling(20).mean())].index
    rows = []
    for stock_id, df in prices.items():
        eligible = df.iloc[60:].loc[start:end]
        for day, row in eligible.loc[eligible.index.isin(bullish)].iterrows():
            score = tech_score_at(row)["score"]
            if score >= CONFIG["min_tech_score_for_signal"]:
                rows.append((day, stock_id, score))
    return pd.DataFrame(rows, columns=["date", "stock_id", "signal_score"])


def schedule_orders(
    signals: pd.DataFrame, sessions: pd.DatetimeIndex, prices: dict[str, pd.DataFrame],
) -> tuple[dict[pd.Timestamp, list[Signal]], int]:
    next_session = dict(zip(sessions[:-1], sessions[1:]))
    orders = defaultdict(list)
    unfilled = 0
    for row in signals.itertuples(index=False):
        day = next_session.get(row.date)
        if day is None:
            continue
        if day not in prices[row.stock_id].index:
            unfilled += 1
            continue
        orders[day].append(Signal(row.stock_id, row.signal_score, getattr(row, "samples", None)))
    for candidates in orders.values():
        candidates.sort(key=lambda order: (-order.score, order.stock_id))
    return orders, unfilled


def plan_exit(
    df: pd.DataFrame, day: pd.Timestamp, entry: float, rule: str,
) -> tuple[pd.Timestamp | None, float | None]:
    i = df.index.get_loc(day)
    if rule == "fixed":
        bars = df.iloc[i : i + CONFIG["hold_days"]]
        outcome = fixed_exit(bars, entry, CONFIG["target_return"], CONFIG["stop_loss"], CONFIG["hold_days"])
        if outcome is not None:
            offset, price = outcome
            return bars.index[offset], price
        return None, None

    peak = entry
    stop = entry - MULT * df["atr"].iat[i - 1]
    hard_stop = round(entry * (1 - CONFIG["stop_loss"]), 10) if rule == "atr_hard" else 0.0
    pending = False
    for date, opening, low, close, atr in df.iloc[i:][["open", "low", "close", "atr"]].itertuples():
        if pending:
            return date, float(opening)
        if low <= hard_stop:
            return date, float(min(opening, hard_stop))
        if close < stop:
            pending = True
        else:
            peak = max(peak, close)
            stop = max(stop, peak - MULT * atr)
    return None, None


def simulate(
    sessions: pd.DatetimeIndex,
    prices: dict[str, pd.DataFrame],
    orders: dict[pd.Timestamp, list[Signal]],
    rules: Rules,
    position_size: float,
    categories: dict[str, str],
) -> pd.DataFrame:
    cash = 1.0
    active: dict[str, Position] = {}
    closing_prices: dict[str, float] = {}
    daily = []
    for day in sessions:
        opening_value = 0.0
        for sid, pos in active.items():
            price = prices[sid].at[day, "open"] if day in prices[sid].index else closing_prices[sid]
            opening_value += pos.shares * price
        nav = cash + opening_value
        exposure_room = max(0.0, nav * rules.max_exposure - opening_value)
        category_counts = Counter(pos.category for pos in active.values())
        entered = 0
        for signal in orders.get(day, []):
            sid = signal.stock_id
            if rules.min_samples is not None and (signal.samples or 0) < rules.min_samples:
                continue
            if sid in active:
                continue
            if rules.max_positions is not None and len(active) >= rules.max_positions:
                break
            category = categories.get(sid, "")
            if rules.max_per_category is not None and category_counts[category] >= rules.max_per_category:
                continue
            budget = min(position_size * nav, exposure_room, cash / (1 + COST))
            # Skip small residual orders rather than consume a slot with a token position.
            if budget < position_size * nav * 0.5:
                break
            df = prices[sid]
            i = df.index.get_loc(day)
            if rules.exit_rule != "fixed" and (i == 0 or pd.isna(df["atr"].iat[i - 1])):
                continue
            entry = float(df.at[day, "open"])
            exit_day, exit_price = plan_exit(df, day, entry, rules.exit_rule)
            active[sid] = Position(budget / entry, category, exit_day, exit_price)
            cash = max(0.0, cash - budget * (1 + COST))
            exposure_room -= budget
            category_counts[category] += 1
            entered += 1

        # Opening orders share the same cash convention across exit rules. Today's
        # sale proceeds become available to the next session's opening orders.
        market_value = 0.0
        exited = []
        for sid, pos in active.items():
            if pos.exit_day == day:
                assert pos.exit_price is not None
                cash += pos.shares * pos.exit_price
                exited.append(sid)
                continue
            if day in prices[sid].index:
                closing_prices[sid] = float(prices[sid].at[day, "close"])
            market_value += pos.shares * closing_prices[sid]
        for sid in exited:
            del active[sid]
            closing_prices.pop(sid, None)
        daily.append((day, cash + market_value, market_value, cash, len(active), entered, len(exited)))
    return pd.DataFrame(
        daily, columns=["date", "nav", "market_value", "cash", "positions", "entries", "exits"],
    ).set_index("date")


def metrics(curve: pd.DataFrame) -> dict[str, float]:
    nav = curve["nav"]
    final = float(nav.iloc[-1])
    peak = nav.cummax().clip(lower=1.0)
    return {
        "return": final - 1,
        "annualized": final ** (252 / len(curve)) - 1,
        "drawdown": float((nav / peak - 1).min()),
        "exposure": float((curve["market_value"] / nav).mean()),
        "entries": int(curve["entries"].sum()),
        "open": int(curve["positions"].iloc[-1]),
    }


def load_categories(path: Path, required: set[str]) -> dict[str, str]:
    df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    if not {"stock_id", "category"} <= set(df.columns):
        raise ValueError("族群匯出須包含 stock_id、category")
    df = df[["stock_id", "category"]].apply(lambda col: col.str.strip())
    categories = df.set_index("stock_id")["category"].to_dict()
    if missing := sorted(sid for sid in required if not categories.get(sid)):
        raise ValueError(f"族群標籤未覆蓋全部進場候選（缺少 {len(missing)} 檔，例如 {', '.join(missing[:10])}）")
    return categories


def cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", type=Path, default=PRICE_DIR, help="含各股票及 TAIEX 的 Parquet 目錄")
    parser.add_argument("--cache", type=Path, help="疊加排程已下載的 FinMind 價格快取，同日取快取資料")
    parser.add_argument("--signals", type=Path, help="Google Sheet Signals 分頁 CSV 匯出，省略時重建近似訊號")
    parser.add_argument("--categories", type=Path, help="含 stock_id、category 欄位的 Watchlist CSV 匯出")
    parser.add_argument("--start", type=date.fromisoformat, help="開始日期，近似訊號預設 2016-01-01")
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--split", type=date.fromisoformat, help="驗證期起日，各期從空手開始")
    parser.add_argument("--position-size", type=float, default=0.20, help="每筆進場目標占淨值比例")
    parser.add_argument("--max-positions", type=int, default=3, help="受限制情境的同時持倉上限")
    parser.add_argument("--max-exposure", type=float, default=0.60, help="受限制情境的開倉後曝險上限")
    parser.add_argument("--max-per-category", type=int, default=2, help="每族群持倉上限，需提供分類 CSV")
    parser.add_argument("--min-samples", type=int, help="增加一組最低樣本數對照，需提供含 samples 的 Signals CSV")
    return parser


def run(args: argparse.Namespace) -> None:
    if not 0 < args.position_size <= args.max_exposure <= 1:
        raise ValueError("部位比例與總曝險須符合 0 < position-size ≤ max-exposure ≤ 1")
    if min(args.max_positions, args.max_per_category) < 1:
        raise ValueError("持倉上限須至少為 1")
    if args.min_samples is not None and (not args.signals or args.min_samples < 1):
        raise ValueError("最低樣本數須至少為 1，並搭配正式 Signals CSV")
    if args.cache is not None and not args.cache.is_dir():
        raise ValueError(f"找不到快取目錄 {args.cache}")
    signals = load_signals(args.signals, require_samples=args.min_samples is not None) if args.signals else None
    if signals is not None and signals.empty:
        raise ValueError("Signals 匯出沒有 BUY")
    start = pd.Timestamp(args.start) if args.start else (
        signals["date"].min() if signals is not None else pd.Timestamp("2016-01-01")
    )
    index_prices = load_symbol(args.prices, args.cache, "TAIEX")
    if index_prices.empty:
        raise ValueError("TAIEX 沒有可用日線")
    index = index_prices["close"]
    end = pd.Timestamp(args.end) if args.end else index.index[-1]
    sessions = index.index[index.index <= end]
    test_sessions = sessions[sessions >= start]
    if test_sessions.empty:
        raise ValueError("指定期間沒有 TAIEX 交易日")
    # Include the previous market session so its close signal can enter on the first test day.
    first_position = sessions.get_loc(test_sessions[0])
    first_signal = sessions[max(0, first_position - 1)]
    if signals is not None:
        signals = signals[signals["date"].between(first_signal, end)]
        stock_ids = sorted(signals["stock_id"].unique())
    else:
        ids = {path.stem for path in args.prices.glob("*.parquet")}
        if args.cache:
            ids.update(path.stem.removeprefix(CACHE_PREFIX) for path in args.cache.glob(f"{CACHE_PREFIX}*.parquet"))
        stock_ids = sorted(ids - {"TAIEX", "TWII"})
    if not stock_ids:
        raise ValueError("指定期間沒有股票資料或 BUY 訊號")
    prices = {}
    for sid in stock_ids:
        bars = load_symbol(args.prices, args.cache, sid)
        prices[sid] = add_indicators(bars.loc[bars.index.isin(sessions)])
    if signals is None:
        signals = proxy_signals(prices, index, first_signal, end)
    off_calendar = ~signals["date"].isin(sessions)
    if off_calendar.any():
        raise ValueError(f"有 {int(off_calendar.sum())} 筆 BUY 日期不在本機 TAIEX 交易日曆")
    orders, unfilled = schedule_orders(signals, sessions, prices)
    candidates = {order.stock_id for day in test_sessions for order in orders.get(day, [])}
    if not candidates:
        raise ValueError("沒有可在指定期間以次一市場交易日開盤成交的訊號")
    categories = load_categories(args.categories, candidates) if args.categories else {}
    category_cap = args.max_per_category if args.categories else None
    limits = (args.max_positions, args.max_exposure, category_cap)
    scenarios = [
        ("A 固定出場／現金限制", Rules("fixed")),
        ("B 固定出場／曝險限制", Rules("fixed", *limits)),
        ("C ATR×3／曝險限制", Rules("atr", *limits)),
        ("D ATR×3＋固定停損／曝險限制", Rules("atr_hard", *limits)),
    ]
    if args.min_samples is not None:
        scenarios.append((f"E 固定出場／至少 {args.min_samples} 筆樣本", Rules("fixed", *limits, args.min_samples)))
    windows = [("全期", test_sessions)]
    if args.split:
        split = pd.Timestamp(args.split)
        before, after = test_sessions[test_sessions < split], test_sessions[test_sessions >= split]
        if before.empty or after.empty:
            raise ValueError("切分日須讓前後兩期都包含交易日")
        windows.extend([("前段", before), ("驗證段", after)])

    proxy_label = f"技術分 ≥{CONFIG['min_tech_score_for_signal']}＋TAIEX 站上 20MA 的近似訊號"
    print(f"訊號來源 {'正式 Signals CSV' if args.signals else proxy_label}")
    if args.cache:
        last_day = test_sessions[-1]
        quotes = sum(last_day in frame.index for frame in prices.values())
        print(f"行情快取 {args.cache}｜同日優先採用快取列｜{last_day:%Y-%m-%d} 有行情 {quotes}/{len(prices)} 檔")
    print(f"候選股票 {len(candidates)} 檔｜次一交易日缺行情而取消 {unfilled} 筆｜族群上限 "
          f"{f'{category_cap} 檔' if categories else '未套用（未提供族群 CSV）'}")
    print(f"目標單筆部位 {args.position_size:.0%}｜每筆來回成本 {COST:.3%}｜"
          f"受限制情境最多 {args.max_positions} 檔、開倉後曝險上限 {args.max_exposure:.0%}")
    for label, days in windows:
        print(f"\n## {label} {days[0]:%Y-%m-%d} ～ {days[-1]:%Y-%m-%d}\n")
        print("| 情境 | 累積淨報酬 | 年化淨報酬 | 最大回撤 | 平均曝險 | 進場筆數 | 期末持倉 |")
        print("|---|---:|---:|---:|---:|---:|---:|")
        for name, rule in scenarios:
            m = metrics(simulate(days, prices, orders, rule, args.position_size, categories))
            print(f"| {name} | {m['return']:+.2%} | {m['annualized']:+.2%} | {m['drawdown']:.2%} | "
                  f"{m['exposure']:.2%} | {m['entries']} | {m['open']} |")
        benchmark = index.reindex(days) / index_prices.at[days[0], "open"]
        drawdown = (benchmark / benchmark.cummax().clip(lower=1.0) - 1).min()
        print(f"\nTAIEX 價格指數基準（全曝險、無成本）累積 {benchmark.iloc[-1] - 1:+.2%}｜回撤 {drawdown:.2%}")


def main() -> None:
    parser = cli()
    try:
        run(parser.parse_args())
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

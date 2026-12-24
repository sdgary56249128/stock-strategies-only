# 策略研究紀錄（本 fork 自訂）

收集外部看到的選股／交易策略，記錄規則、來源、回測結果與結論。
**這裡的策略都不會影響每天的選股**；確認有效、也決定採用後，才會另外改到正式流程。

- 每個策略一個檔案：`strategies/<英文-id>.md`（檔名只用英文，見 AGENTS.md）
- 回測程式放 `research/`，結果寫回該策略檔的「回測結果」
- 狀態：`待回測` → `回測中` → `有效`／`無效`／`參考` → `已採用`

## 離線投組回測

從 repo 根目錄執行。已安裝的 Python 環境可直接使用，回測只讀取本機 Parquet 與 CSV。初次安裝依賴或取得尚未保存的行情才需要連線。

```sh
.venv/bin/python -m research.backtest_portfolio --split 2022-01-01
```

預設行情位置是 `research/data/TaiwanStockPrice/`，包含 `TAIEX.parquet` 和股票代號命名的檔案。可用 `--prices` 選擇封存的資料版本。把 Parquet 目錄與 Signals 匯出一起封存，即可重跑同一個期間。日常排程累積的行情可用 `--cache .cache/finmind` 疊加，同日有兩筆則取快取列。個股快取終止日期可能不同。比較長期策略時，建議將 `--end` 固定在股票池資料覆蓋齊全的日期。

正式訊號可從 Google Sheet 將 Signals 分頁匯出成 CSV。回測使用 `date`、`stock_id`、`action`、`signal_score`，以次一市場交易日開盤買入。可用 Watchlist 匯出的 `stock_id`、`category` 啟用族群上限。Signals 的 `samples` 欄可另外驗證樣本門檻。下例同時比較最低 8 筆樣本的固定出場方案。

```sh
.venv/bin/python -m research.backtest_portfolio \
  --signals /path/to/Signals.csv --categories /path/to/Watchlist.csv \
  --cache .cache/finmind --min-samples 8
```

可用 `--start`、`--end` 和 `--split` 指定日期，並用 `--position-size`、`--max-positions`、`--max-exposure`、`--max-per-category` 調整投組限制。省略 Signals 時用技術分及大盤濾鏡重建近似訊號。紙上成交、費用、淨值計算及實驗結果見 [資金控管研究](strategies/position-sizing.md#離線回測結果)。

## 股票池偏差（2026-12-24）

用現在的成分股往回測會大幅偏高：每月換股同樣的規則，換成當時的股票池後年化少 8～25 個百分點。表中 2026-12-24 以前的選股研究（出場規則、月營收、法人買超、風險控管）都用現在的 153 檔，**報酬的絕對數字偏高，只能看相對差異**，還沒有用當時的股票池重測。試過的規則記在 `trials.csv`。

## 策略總表

| ID | 名稱 | 來源 | 類型 | 狀態 | 結論 |
|---|---|---|---|---|---|
| [current-v3](strategies/current-v3.md) | 目前使用中（原作者 V3.2） | 原作者 kevin801221 | 綜合評分 | 已採用 | 每天 14:30 選股使用中 |
| [xq-macd-bb-ma20](strategies/xq-macd-bb-ma20.md) | MACD 翻紅＋布林開口＋站上 20MA | XQ 全球贏家 FB 2026-11-16 | 順勢 | 待回測 | — |
| [atr-trailing-exit](strategies/atr-trailing-exit.md) | ATR 移動停損（出場） | Chandelier Exit | 出場規則 | 有效（初步） | ATR×3 明顯優於現行；加 -10% 停損上限更好（最慘單筆 -28%→-19%） |
| [revenue-momentum](strategies/revenue-momentum.md) | 月營收動能 | 台股常見 | 基本面動能 | 有效（初步） | BUY 裡營收創 12 月新高的，兩段期間報酬約 2 倍；建議先只顯示 |
| [trust-buying-streak](strategies/trust-buying-streak.md) | 投信連續買超 | 台股常見 | 籌碼 | 無效 | 2021 年後效果消失 |
| [dealer-buying](strategies/dealer-buying.md) | 自營商買超、三大法人同買 | 使用者提議 | 籌碼 | 無效／參考 | 自營商買超近年是反指標；三大法人連 3 天同買方向好但樣本少 |
| [big-holder](strategies/big-holder.md) | 大戶動向（券商分點、集保大戶） | 使用者提議 | 籌碼 | 累積資料中 | 2026-12-11 起每週存集保大戶持股，約 2027-06 回測；分點需付費 |
| [relative-strength](strategies/relative-strength.md) | 相對強度排名 | 動能效果 | 動能 | 參考（證據不足） | 併入 monthly-rotation；用當時的股票池重測後優勢幾乎消失 |
| [high-52w-breakout](strategies/high-52w-breakout.md) | 52 週新高突破 | George & Hwang | 順勢／突破 | 待回測 | — |
| [pullback-rsi](strategies/pullback-rsi.md) | 多頭拉回買進（RSI2） | Larry Connors | 均值回歸 | 待回測 | — |
| [margin-retreat](strategies/margin-retreat.md) | 融資減少、股價上漲 | 台股常見 | 籌碼 | 待回測 | — |
| [foreign-holding-up](strategies/foreign-holding-up.md) | 外資持股比例上升 | 台股常見 | 籌碼 | 待回測 | — |
| [value-yield](strategies/value-yield.md) | 低本益比＋高殖利率 | 價值投資 | 價值 | 待回測 | — |
| [ma-squeeze-breakout](strategies/ma-squeeze-breakout.md) | 均線糾結後突破 | 台股常見 | 型態 | 待回測 | — |
| [seasonality](strategies/seasonality.md) | 季節性（作帳、元月、除息） | 日曆效應 | 時間 | 待回測 | — |
| [market-timing-plus](strategies/market-timing-plus.md) | 大盤擇時加強版 | 現行濾鏡延伸 | 濾鏡 | 部分完成 | 緩衝帶／連日確認／季線都沒有穩定勝過現行月線，維持現行 |
| [position-sizing](strategies/position-sizing.md) | 資金控管 | 風險管理 | 風險管理 | 參考 | 已有離線投組初測，待用正式 BUY 驗證 |
| [risk-controls](strategies/risk-controls.md) | 同族群上限、高波動模式、均線減碼 | 使用者提議 | 風險管理 | 無效／參考 | 兩條選股限制都沒有穩定改善；跌破季線減半可降低回撤，但報酬較少 |
| [monthly-rotation](strategies/monthly-rotation.md) | 每月換股：強勢股、營收創高 | 動能與營收研究 | 動能 | 參考（證據不足） | 用當時的股票池重測後，1 年贏大盤只有 44～59%，回撤更深；繼續紙上追蹤，不採用 |
| [market-prediction-v1](strategies/market-prediction-v1.md) | 大盤方向預測模型 v1 | 使用者提議 | 機器學習 | 無效 | 跳空可預測（AUC 0.85）但無法交易；盤中與 5 日無優勢 |
| [index-trend-futures](strategies/index-trend-futures.md) | 大盤趨勢跟隨（微台指） | 使用者提議 | 大盤擇時 | 有效（初步） | 站上季線做多：26 年回撤 -66%→-23%，年化 5.8%→9.3% |
| [dca-leveraged](strategies/dca-leveraged.md) | 定期定額扣正2 | 使用者提議 | 資產配置 | 參考 | 模擬多半勝過 1 倍，但最大回撤 -53%～-90%；最多放一小部分 |

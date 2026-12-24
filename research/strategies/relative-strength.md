# 相對強度排名

- **來源**：動能效果（Jegadeesh & Titman 1993 等）；Claude 推薦，2026-11-17
- **類型**：動能
- **狀態**：參考（證據不足，2026-12-24），見 [monthly-rotation](monthly-rotation.md)
- **資料**：TaiwanStockPrice；原作者已有 `stock_strategies/factors/momentum.py`

## 規則

- 追蹤清單內所有股票，依近 3～6 個月漲幅（跳過最近 1 個月）排名
- 只買排名前 20%
- 每週或每月重新排名、換股

## 為什麼值得測

強者恆強，是學術證據最多的效果之一；也能拿來當其他策略的排序方式（例如 XQ 策略一天選出 20 檔時挑哪幾檔）。

## 疑慮

- 只有 54 檔，前 20% 約 10 檔，樣本小
- 大盤急跌反轉時動能股跌最兇

## 回測結果

見 [monthly-rotation](monthly-rotation.md)

## 結論

用當時的股票池重測後優勢幾乎消失，只紙上追蹤

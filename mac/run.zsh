#!/bin/zsh
# fork 自訂：Mac launchd 排程執行選股（GitHub 免費排程常延遲數小時）
#   zsh mac/run.zsh premarket   # 08:00 夜盤盤前快報
#   zsh mac/run.zsh daily       # 14:30 收盤選股
#   zsh mac/run.zsh chips       # 16:30 盤後籌碼
#   zsh mac/run.zsh tdcc        # 週六、日 12:00 集保大戶週報（同一週只發一次）
#   zsh mac/run.zsh alert       # 每天 17:00 持股價位與轉帳提醒（有碰到才發）
#   zsh mac/run.zsh etf         # 18:30、21:30 00981A／0050／00919 成分股變化（有變化才發）
#   zsh mac/run.zsh asset       # 週一到週五 17:30 每日資產變化
#   zsh mac/run.zsh assetweek   # 週六 09:00 每週資產變化
#   zsh mac/run.zsh assetmonth  # 每月 1 日 09:10 每月資產變化
# 失敗時推 Telegram；紀錄在 ~/Library/Logs/stock-<job>.log

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
REPO=${0:A:h:h}
JOB=$1
ARGS=()
case $JOB in
  premarket) SCRIPT=premarket.py; NAME="夜盤盤前快報" ;;
  daily)     SCRIPT=main.py;      NAME="收盤選股"; export WAIT_FOR_DATA=1 ;;
  chips)     SCRIPT=chips_report.py; NAME="盤後籌碼" ;;
  tdcc)      SCRIPT=tdcc_report.py;  NAME="集保大戶週報" ;;
  alert)     SCRIPT=price_alert.py;  NAME="持股提醒" ;;
  etf)       SCRIPT=etf_report.py;   NAME="ETF 成分股追蹤" ;;
  asset)     SCRIPT=asset_report.py; ARGS=(daily);  NAME="每日資產" ;;
  assetweek) SCRIPT=asset_report.py; ARGS=(weekly); NAME="每週資產" ;;
  assetmonth) SCRIPT=asset_report.py; ARGS=(monthly); NAME="每月資產" ;;
  *) echo "用法: zsh mac/run.zsh premarket|daily|chips|tdcc|alert|etf|asset|assetweek|assetmonth"; exit 2 ;;
esac
LOG=~/Library/Logs/stock-$JOB.log
cd "$REPO" || exit 1

# wait up to 2 minutes for the network after wake from sleep
for i in {1..24}; do
  curl -s -m5 -o /dev/null https://api.telegram.org && break
  sleep 5
done

{
  echo "── $(date '+%F %T') 開始 $NAME"
  uv run python "$SCRIPT" $ARGS
  code=$?
  echo "── $(date '+%F %T') 結束 exit=$code"
  # 選股跑完接著發微台指模擬交易（紙上交易）；失敗不影響選股結果
  if [[ $JOB == daily && $code == 0 ]]; then
    echo "── $(date '+%F %T') 開始 微台指模擬"
    uv run python index_trend_report.py || echo "⚠️ 微台指模擬失敗"
  fi
  # 週五選股跑完接著發週報
  if [[ $JOB == daily && $code == 0 && $(date +%u) == 5 ]]; then
    echo "── $(date '+%F %T') 開始 週報"
    uv run python weekly_report.py
    code=$?
    NAME="週報"
    echo "── $(date '+%F %T') 結束 exit=$code"
  fi
} >> "$LOG" 2>&1

if [[ $code != 0 ]]; then
  tail_text=$(tail -8 "$LOG")
  uv run python -c '
import sys
from dotenv import load_dotenv; load_dotenv(".env")
from stock_strategies.notify import send_telegram
name, log = sys.argv[1], sys.argv[2]
send_telegram(f"❌ Mac 排程執行失敗：{name}\n\n{log[-1500:]}\n\n👉 回 Claude 說「選股排程失敗了」".replace("*", "").replace("_", " ").replace("`", "")
)' "$NAME" "$tail_text" >> "$LOG" 2>&1
fi
exit $code

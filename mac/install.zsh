#!/bin/zsh
# 安裝／更新 Mac 上的選股排程（週一到週五 08:00 盤前快報、14:30 收盤選股、16:30 盤後籌碼；週六、日 12:00 集保大戶週報；每天 17:00 持股提醒；週一到週五 18:30、21:30 ETF 成分股；週一到週五 17:30、週六 09:00、每月 1 日 09:10 資產變化；常駐 個人持股網頁 127.0.0.1:8796）
DIR=${0:A:h}
for job in premarket daily chips tdcc alert etf asset assetweek assetmonth dashboard; do
  cp "$DIR/com.uq.stock-$job.plist" ~/Library/LaunchAgents/
  launchctl bootout gui/$(id -u)/com.uq.stock-$job 2>/dev/null
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.uq.stock-$job.plist && echo "✅ com.uq.stock-$job"
done

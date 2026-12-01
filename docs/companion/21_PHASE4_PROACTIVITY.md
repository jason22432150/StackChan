# 21｜Phase 4 部分交付：主動互動安全閘門

狀態：部分實作，未完成 MVP，不進入 Phase 5。

- P4-01/02：新增 SQLite 持久化主動互動額度／安靜時段／專注／語音服務與預算 gate。既有手動 pet plan push 接入會話、對話及文字冷卻檢查；不強制寫入 IDLE。安靜或專注時避免可能轉頭的活動。真實 TTS 尚未有，未開啟自主語音；無自動排程。
- P4-02：雲端寵物 planner 將真實請求嘗試（包括失敗）計入每日次數，尚無實際 USD 費用計量。
- P4-05 部分：拒絕非目前 WebSocket 的控制指令，退出 Companion 或替換連線取消音訊回合。舊連線斷開不得取消新連線回合。
- 為避免覆蓋播音，在收到 STOP 或重置 session 之前保守視為對話未完成；目前韌體未可靠回報 playback.done，需後續實機確認。
- P4-03 / P4-04：未修改韌體，開機模式及 SD 頁仍未完成。模擬 Agent 事件、未讀摘要及 MVP 全量驗收亦未完成。

## 驗證

- 在隔離的 Python 3.13 環境使用既有 proactive_log schema 的暫存 SQLite，執行新政策單測：12 passed。涵蓋跨午夜、專注、對話、非 Companion、無 TTS、無預算、每日額度、間隔及重開資料庫。
- 未能 clone 完整 repo（環境 DNS 無法解析 GitHub），未執行整套 Coordinator 測試或整合測試；沒有此分支的 Actions 紀錄。未安裝 ESP-IDF，未編譯或燒錄。
- 原廠 Xiaozhi、韌體、partition、eFuse、SD 未變更；沒有硬體操作、真實雲端請求或格式化。
- 回退：使用 Git revert 本次 commit 還原程式；既有 proactive_log 表沒有 schema 變更。保留資料庫備份，不刪除記憶。

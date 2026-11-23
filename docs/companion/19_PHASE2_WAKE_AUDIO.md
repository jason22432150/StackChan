# 19｜Phase 2 喚醒詞位置與音訊路徑決策

> 記錄**可測程式碼事實**與**尚未實機驗證**的項目。不可把本文件當成「喚醒詞已達標」的證明。

## 1. 決策摘要（Phase 2 預設）

| 項目 | 決策 | 理由 |
|---|---|---|
| 第一喚醒入口 | **觸控 TALK** | 可靠、低誤觸、不與 Xiaozhi AFE 爭用 |
| 喚醒詞路徑 | **Pi 端 stub／後續模型** | 避免未經驗證就在 ESP32 常駐 ESP-SR |
| 裝置端 ESP-SR | **延後 spike** | 與原廠 Xiaozhi 共用 Audio Codec／AFE，風險高（R-03） |
| 音訊編碼 | **SCA1 + PCM16 LE @ 24 kHz mono** | 與 `Board`/`AUDIO_*_SAMPLE_RATE` 對齊，先不做 Opus |
| 取消語意 | 觸控 STOP → 立即 `EnableOutput(false)` → `dialogue.cancel` | 遲到影格以 generation／stream_id 丟棄 |

## 2. 已實作（本機／建置可驗證）

- 韌體：`AudioSession` 觸控收音上行、下行 SCA1 播放、STOP 立即停播、onClose 釋放 Codec
- Pi：`AudioPipeline` mock STT／LLM／TTS、取消後丟棄遲到回覆
- Pi：`WakeWordDetector` 可注入關鍵字事件的 stub（**非真實 ASR**）
- 協定：`audio.begin`／`audio.end`／`wake.detected`／`dialogue.cancel`／`playback.done`

## 3. 尚未實機驗證（不得宣稱 PASS）

- P2-01：20 輪觸控問答環回穩定性、延遲與丟包
- P2-02：實機觸控中止喇叭延遲；切回原廠 AI.AGENT 音訊不衝突
- P2-03：安靜環境關鍵字 10 次 ≥8 次（本階段 **未測**）
- P2-04：真實雲端 STT／TTS（無金鑰僅 mock）

## 4. 回退

- 關閉 Companion App（warm reboot → Launcher）；原廠入口保留
- Pi 停用 mock 管線或回退至僅控制通道（Phase 1 行為）
- **不寫入 eFuse**；本階段不自動燒錄

## 5. 後續 spike 建議

1. 量測 Companion 開啟期間 heap／CPU；對照 Xiaozhi 閒置
2. 若需裝置端喚醒：獨立 branch 實驗 ESP-SR，與 Xiaozhi 互斥啟動，不可預設常駐
3. 真實 STT／TTS 僅在使用者提供金鑰後啟用

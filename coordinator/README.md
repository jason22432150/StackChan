# StackChan Companion Coordinator（Raspberry Pi）

單一 Python 服務：FastAPI + asyncio + SQLite + systemd。  
**Phase 2** 在 Phase 1 控制通道之上加入雙向 PCM 音訊管線（mock STT／LLM／TTS）、取消與過期丟棄。

## 本機執行（開發）

```bash
cd coordinator
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

- `GET /health`（`phase: 2`）
- `WS /ws/device`（可加 `?token=` 或 Header `X-StackChan-Token`）
  - JSON：hello／heartbeat／audio.begin／audio.end／stop／dialogue.cancel／wake.detected
  - Binary：SCA1 PCM16 LE 影格
- `POST /api/device/push`：測試下發 `text.show` / `motion.set` 等

## 設定

- 複製 `config.example.yaml` 為 `config.yaml`（可選）
- `STACKCHAN_DEVICE_TOKEN` 可覆寫 `device.token`
- API Key 只放環境變數或本機 `.env`，**禁止提交 Git**

## 安全

- 僅供信任 LAN；不要 Port Forward
- 無 Companion 活動會話時拒絕 UI／動作／音訊推送（模式隔離）
- 不寫入任何 ESP32 eFuse
- 無金鑰時僅 mock，不連真實雲端
- 本階段不自動部署 systemd、不自動燒錄韌體

## 喚醒策略（Phase 2）

- 預設：**觸控為第一入口**；Pi `WakeWordDetector` 為可測 stub
- 詳見 `docs/companion/19_PHASE2_WAKE_AUDIO.md`

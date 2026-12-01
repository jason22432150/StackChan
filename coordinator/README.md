# StackChan Companion Coordinator（Raspberry Pi）

單一 Python 服務：FastAPI + asyncio + SQLite + systemd。  
**Phase 3** 提供多模型切換、寵物興趣、AI planner（白名單＋本機 fallback）、長期記憶 API。

## 本機執行（開發）

```bash
cd coordinator
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

### 主要端點

| 方法 | 路徑 | 說明 |
|---|---|---|
| GET | `/health` | `phase: 3`、`provider_modes` |
| GET | `/api/status` | 寵物狀態／興趣／今日用量 |
| GET/PATCH | `/api/config` | 讀取／切換 `active_provider`（不刷機） |
| POST | `/api/pet/plan` | AI 或 local 選活動；可選 `push` |
| GET/POST | `/api/pet/interests*` | 查詢／bump／reset |
| GET/POST/DELETE | `/api/memories*` | 查看／新增／刪除／清空 |
| WS | `/ws/device` | 控制＋SCA1 音訊 |

## 多模型（無金鑰＝mock）

見 `.env.example`：`PROVIDER_A_*` / `PROVIDER_B_*`（或 `OPENAI_API_KEY` / `GEMINI_API_KEY`）。  
未設定金鑰時永遠走 mock，單元測試不連外。

## 安全

- 僅供信任 LAN；不要 Port Forward
- 金鑰只在 Pi 環境變數；禁止進 Git／韌體
- 寵物活動必經白名單；超額／雲端失敗 → 本機加權 fallback
- 不寫入任何 ESP32 eFuse；本階段不自動燒錄

# 20｜Phase 3 多模型與 AI 自主寵物（本機交付紀錄）

> 記錄**可測程式碼事實**。有金鑰的真實雲端呼叫與長時間寵物行為**不宣稱實機 PASS**。

## 1. 本階段完成（可在目前環境驗證）

| ID | 內容 | 驗證方式 |
|---|---|---|
| P3-01 | Provider A/B 真實適配器（OpenAI-compatible httpx）＋無金鑰 mock | `provider_modes`、pytest；無 key 不連外 |
| P3-02 | SQLite 狀態／偏好／memories／用量；可查看／刪除／清除 | `/api/memories*`、`schema_version=2` |
| P3-03 | 五項興趣、單日 +5 上限、重置、活動對應 | `InterestEngine` 單測與 `/api/pet/interests/*` |
| P3-04 | AI planner + 白名單 + 超額／斷線 local fallback | `PetPlanner` 單測、`POST /api/pet/plan` |

## 2. 設定切換（不刷機）

```http
PATCH /api/config
{"llm":{"active_provider":"provider_b"}}
```

僅改 Pi 執行期設定；StackChan 韌體無需重燒。

## 3. 環境變數（金鑰）

見 `coordinator/.env.example`。未設定時 `/health` 的 `provider_modes` 為 `mock`。

## 4. 尚未實機／有金鑰才驗證

- 兩個真實雲端服務端到端問答與寵物規劃
- 長時間 Companion 內 AI 主導日常活動體感
- 費用／延遲實測數字
- Phase 4：開機模式、主動互動 PET-04～06、SD 頁

## 5. 回退與安全

- 回退：還原 Coordinator commit／停用服務；裝置仍用既有 Companion 韌體
- **無 eFuse 寫入**；本階段**未改韌體、未燒錄**
- 模型輸出必經白名單；非法 action 改本機加權選擇

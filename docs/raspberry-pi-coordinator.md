# Raspberry Pi Coordinator（使用 uv）

路徑以實際為準，例：`~/Desktop/StackChan/coordinator`

```bash
cd ~/Desktop/StackChan/coordinator

# 首次／依賴變更：用 uv 安裝（含 dev）
uv sync --extra dev
# 若尚無 uv.lock，可改：
# uv pip install -e ".[dev]"

cp -n config.example.yaml config.yaml   # 可選；已有則跳過

# 對外給 StackChan 連：綁 0.0.0.0
uv run uvicorn app.main:app --host 0.0.0.0 --port 8765
```

健康檢查（另開 SSH）：

```bash
curl -s http://127.0.0.1:8765/health
```

測試：

```bash
uv run pytest
```

## 從 Mac 同步 Phase 2 程式（在 Mac 執行，不要在 Pi 上 scp）

Pi 目前若仍是舊 `receive_json`，需先同步。在 **Mac** 終端：

```bash
cd /Users/guo/project/stack-chan/StackChan

scp coordinator/app/device_ws.py \
    coordinator/app/main.py \
    coordinator/app/protocol.py \
    coordinator/app/audio_frames.py \
    coordinator/app/audio_pipeline.py \
    coordinator/app/wake_word.py \
    user@192.168.50.201:~/Desktop/StackChan/coordinator/app/
```

同步後在 Pi：`Ctrl+C` 停掉舊 uvicorn，再 `uv run uvicorn ...` 重啟。

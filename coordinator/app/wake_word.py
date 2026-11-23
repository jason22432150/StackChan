"""喚醒詞介面與 Phase 2 決策說明。

決策（可測程式碼事實，非實機正確率）：
- ESP32-S3 上 Xiaozhi 已使用 ESP-SR AFE；Companion 與原廠共用同一 Audio Codec。
- Phase 2 預設：**觸控為第一優先入口**；喚醒詞採 **Pi 端偵測路徑**（裝置可選送低負載上行）。
- 裝置端 ESP-SR 常駐喚醒列為後續 spike，避免與 Xiaozhi AFE 爭用未經驗證就宣稱完成。
- 本模組提供可測 stub；**不宣稱**安靜環境 10 次 ≥8 次實機達標。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class WakeSource(str, Enum):
    TOUCH = "touch"
    KEYWORD = "keyword"


@dataclass(slots=True)
class WakeEvent:
    source: WakeSource
    keyword_id: str | None = None


class WakeWordDetector:
    """Pi 端喚醒詞 stub：可注入事件供測試；真實模型留待後續。"""

    def __init__(self, keyword_name: str = "小智") -> None:
        self.keyword_name = keyword_name
        self.enabled = True
        self._pending: list[WakeEvent] = []

    def inject_keyword(self, keyword_id: str | None = None) -> None:
        self._pending.append(WakeEvent(source=WakeSource.KEYWORD, keyword_id=keyword_id or self.keyword_name))

    def poll(self) -> WakeEvent | None:
        if not self._pending:
            return None
        return self._pending.pop(0)

    def feed_pcm(self, pcm: bytes, *, sample_rate: int) -> WakeEvent | None:
        """真實引擎可在此做推論；Phase 2 stub 忽略 PCM，僅回傳已注入事件。"""
        _ = pcm, sample_rate
        if not self.enabled:
            return None
        return self.poll()

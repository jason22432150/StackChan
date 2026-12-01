"""語音回合管線：收音 → mock STT/LLM/TTS → 下發，支援取消與過期丟棄（Phase 2）。"""

from __future__ import annotations

import asyncio
import logging
import math
import struct
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app.audio_frames import CODEC_PCM16_LE, AudioFrame, encode_frame
from app.protocol import make_envelope
from app.providers import get_provider

logger = logging.getLogger(__name__)

PushJson = Callable[[dict[str, Any]], Awaitable[None]]
PushBinary = Callable[[bytes], Awaitable[None]]


@dataclass
class VoiceTurn:
    turn_id: str
    uplink_stream_id: int
    sample_rate: int = 24000
    channels: int = 1
    codec: str = "pcm16le"
    cancelled: bool = False
    pcm_chunks: list[bytes] = field(default_factory=list)
    downlink_stream_id: int | None = None


class AudioPipeline:
    """單一裝置語音管線；取消後遲到影格／回覆一律丟棄。"""

    def __init__(self, *, active_provider: str = "provider_a", max_uplink_bytes: int = 480_000) -> None:
        self.active_provider = active_provider
        self.max_uplink_bytes = max_uplink_bytes
        self._turn: VoiceTurn | None = None
        self._lock = asyncio.Lock()
        self._generation = 0

    @property
    def current_turn_id(self) -> str | None:
        return self._turn.turn_id if self._turn else None

    @property
    def has_active_turn(self) -> bool:
        # Until explicit STOP/session reset, do not assume the device finished playback.
        return self._turn is not None and not self._turn.cancelled

    async def begin_uplink(self, *, stream_id: int, sample_rate: int, channels: int, codec: str, reason: str) -> str:
        async with self._lock:
            # 新回合取代舊回合
            if self._turn and not self._turn.cancelled:
                self._turn.cancelled = True
            turn_id = f"turn-{stream_id}"
            self._turn = VoiceTurn(
                turn_id=turn_id,
                uplink_stream_id=stream_id,
                sample_rate=sample_rate or 24000,
                channels=channels or 1,
                codec=codec or "pcm16le",
            )
            self._generation += 1
            logger.info("audio uplink begin turn=%s reason=%s", turn_id, reason)
            return turn_id

    async def append_frame(self, frame: AudioFrame) -> None:
        async with self._lock:
            turn = self._turn
            if turn is None or turn.cancelled:
                return
            if frame.stream_id != turn.uplink_stream_id:
                return
            if frame.codec_id != CODEC_PCM16_LE:
                return
            total = sum(len(c) for c in turn.pcm_chunks) + len(frame.payload)
            if total > self.max_uplink_bytes:
                logger.warning("uplink oversize, drop remaining for %s", turn.turn_id)
                return
            turn.pcm_chunks.append(frame.payload)

    async def end_uplink(
        self,
        *,
        stream_id: int,
        push_json: PushJson,
        push_binary: PushBinary,
    ) -> None:
        async with self._lock:
            turn = self._turn
            if turn is None or turn.cancelled or turn.uplink_stream_id != stream_id:
                return
            pcm = b"".join(turn.pcm_chunks)
            turn_id = turn.turn_id
            sample_rate = turn.sample_rate
            gen = self._generation

        await push_json(make_envelope("state.set", {"state": "THINKING"}).to_dict())
        user_text = mock_stt(pcm, sample_rate=sample_rate)
        provider = get_provider(self.active_provider)
        try:
            reply = await provider.generate_reply({}, user_text)
        except Exception as exc:  # noqa: BLE001 — 雲端失敗改短句，避免背景 task 未捕捉例外
            logger.warning("generate_reply failed (%s), use fallback text", type(exc).__name__)
            from app.providers.base import ReplyResult

            reply = ReplyResult(
                text="（雲端忙碌，我先安靜一下。）",
                provider=provider.name,
                meta={"mock": False, "fallback": True},
            )

        async with self._lock:
            if self._generation != gen or self._turn is None or self._turn.cancelled or self._turn.turn_id != turn_id:
                logger.info("drop stale reply for %s", turn_id)
                return
            # 限制在正 int32，避免裝置端 ArduinoJson 以 int 解析失敗變成 0（有字幕無聲）
            downlink_id = (int(self._turn.uplink_stream_id) + 1) & 0x7FFFFFFF
            if downlink_id == 0:
                downlink_id = 1
            self._turn.downlink_stream_id = downlink_id

        await push_json(make_envelope("state.set", {"state": "SPEAKING"}).to_dict())
        await push_json(
            make_envelope(
                "text.show",
                {"text": reply.text[:160], "partial": False, "turn_id": turn_id},
            ).to_dict()
        )
        await push_json(
            make_envelope("expression.set", {"name": "happy", "duration_ms": 2000}).to_dict()
        )
        await push_json(
            make_envelope(
                "audio.begin",
                {
                    "stream_id": downlink_id,
                    "codec": "pcm16le",
                    "sample_rate": sample_rate,
                    "channels": 1,
                    "reason": "tts",
                    "turn_id": turn_id,
                },
            ).to_dict()
        )

        tts_pcm = mock_tts_pcm(reply.text, sample_rate=sample_rate)
        chunk = 960 * 2  # 20ms @ 24kHz mono PCM16
        seq = 0
        for offset in range(0, len(tts_pcm), chunk):
            async with self._lock:
                if self._generation != gen or self._turn is None or self._turn.cancelled:
                    logger.info("cancel mid-tts turn=%s", turn_id)
                    return
            piece = tts_pcm[offset : offset + chunk]
            await push_binary(
                encode_frame(
                    AudioFrame(stream_id=downlink_id, sequence=seq, codec_id=CODEC_PCM16_LE, payload=piece)
                )
            )
            seq += 1
            await asyncio.sleep(0)  # 讓出事件迴圈

        async with self._lock:
            if self._generation != gen or self._turn is None or self._turn.cancelled:
                return
        await push_json(
            make_envelope(
                "audio.end",
                {"stream_id": downlink_id, "reason": "tts_done", "turn_id": turn_id},
            ).to_dict()
        )
        await push_json(make_envelope("state.set", {"state": "IDLE"}).to_dict())

    async def cancel(self, *, turn_id: str | None = None, reason: str = "touch") -> None:
        async with self._lock:
            if self._turn is None:
                return
            if turn_id is not None and self._turn.turn_id != turn_id:
                return
            self._turn.cancelled = True
            self._generation += 1
            logger.info("dialogue cancelled turn=%s reason=%s", self._turn.turn_id, reason)


def mock_stt(pcm: bytes, *, sample_rate: int) -> str:
    """無金鑰 stub：依音量／長度產生可測文字，不呼叫雲端。"""
    if not pcm:
        return "（沒有聽到聲音）"
    samples = memoryview(pcm).cast("h") if len(pcm) >= 2 else []
    if not samples:
        return "（無法解析音訊）"
    # 粗略能量
    n = min(len(samples), sample_rate)  # 最多 1 秒
    energy = sum(abs(int(samples[i])) for i in range(n)) / max(n, 1)
    duration_ms = int(len(pcm) / 2 / sample_rate * 1000)
    if energy < 50:
        return f"（安靜 {duration_ms}ms）"
    return f"你好，這是 mock STT（{duration_ms}ms）"


def mock_tts_pcm(text: str, *, sample_rate: int = 24000) -> bytes:
    """產生短促可聽的正弦波 PCM，長度與文字相關；不存檔、不連外。"""
    # 至少約 1.2s，振幅拉高，方便實機確認喇叭路徑（仍遠低於滿幅避免爆音）
    duration_s = min(2.5, max(1.2, 0.45 + 0.04 * len(text)))
    n = int(sample_rate * duration_s)
    freq = 880.0
    amp = 20000
    out = bytearray()
    for i in range(n):
        # 簡單 ADSR 避免爆音
        t = i / sample_rate
        env = 1.0
        if i < sample_rate * 0.02:
            env = i / (sample_rate * 0.02)
        remain = n - i
        if remain < sample_rate * 0.05:
            env = max(0.0, remain / (sample_rate * 0.05))
        sample = int(amp * env * math.sin(2 * math.pi * freq * t))
        out.extend(struct.pack("<h", max(-32767, min(32767, sample))))
    return bytes(out)

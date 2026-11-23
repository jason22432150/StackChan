"""音訊影格與語音管線（mock STT/TTS、取消）測試。"""

from __future__ import annotations

import pytest

from app.audio_frames import CODEC_PCM16_LE, AudioFrame, decode_frame, encode_frame
from app.audio_pipeline import AudioPipeline, mock_stt, mock_tts_pcm
from app.wake_word import WakeSource, WakeWordDetector


def test_sca1_roundtrip():
    frame = AudioFrame(stream_id=7, sequence=3, codec_id=CODEC_PCM16_LE, payload=b"\x01\x02\x03\x04")
    raw = encode_frame(frame)
    decoded = decode_frame(raw)
    assert decoded.stream_id == 7
    assert decoded.sequence == 3
    assert decoded.payload == b"\x01\x02\x03\x04"
    assert raw[:4] == b"SCA1"


def test_mock_stt_and_tts():
    pcm = mock_tts_pcm("測試", sample_rate=24000)
    assert len(pcm) > 1000
    assert len(pcm) % 2 == 0
    text = mock_stt(pcm, sample_rate=24000)
    assert "mock STT" in text or "安靜" in text or "你好" in text


@pytest.mark.asyncio
async def test_pipeline_cancel_drops_stale_reply():
    pipeline = AudioPipeline()
    pushed: list[dict] = []
    binaries: list[bytes] = []

    async def push_json(data: dict) -> None:
        pushed.append(data)

    async def push_binary(data: bytes) -> None:
        binaries.append(data)

    turn_id = await pipeline.begin_uplink(
        stream_id=1, sample_rate=24000, channels=1, codec="pcm16le", reason="test"
    )
    await pipeline.append_frame(
        AudioFrame(stream_id=1, sequence=0, codec_id=CODEC_PCM16_LE, payload=b"\x00\x10" * 100)
    )
    await pipeline.cancel(turn_id=turn_id, reason="touch")
    await pipeline.end_uplink(stream_id=1, push_json=push_json, push_binary=push_binary)
    # 取消後不應再送 TTS 二進位
    assert binaries == []


@pytest.mark.asyncio
async def test_pipeline_happy_path_produces_text_and_audio():
    pipeline = AudioPipeline()
    pushed: list[dict] = []
    binaries: list[bytes] = []

    async def push_json(data: dict) -> None:
        pushed.append(data)

    async def push_binary(data: bytes) -> None:
        binaries.append(data)

    await pipeline.begin_uplink(stream_id=2, sample_rate=24000, channels=1, codec="pcm16le", reason="talk")
    # 注入有能量的假 PCM
    loud = (b"\x00\x40" * 2400)  # ~100ms
    await pipeline.append_frame(AudioFrame(stream_id=2, sequence=0, codec_id=CODEC_PCM16_LE, payload=loud))
    await pipeline.end_uplink(stream_id=2, push_json=push_json, push_binary=push_binary)

    types = [p.get("type") for p in pushed]
    assert "text.show" in types
    assert "audio.begin" in types
    assert "audio.end" in types
    assert len(binaries) > 0
    decode_frame(binaries[0])


def test_wake_word_stub_inject():
    det = WakeWordDetector(keyword_name="小智")
    assert det.poll() is None
    det.inject_keyword()
    ev = det.feed_pcm(b"\x00\x00", sample_rate=16000)
    assert ev is not None
    assert ev.source == WakeSource.KEYWORD

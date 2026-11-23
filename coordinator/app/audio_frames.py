"""SCA1 二進位音訊影格編解碼（Phase 2）。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

MAGIC = b"SCA1"
HEADER_SIZE = 16
CODEC_PCM16_LE = 1
CODEC_OPUS = 2
MAX_PAYLOAD_BYTES = 8 * 1024


@dataclass(slots=True)
class AudioFrame:
    stream_id: int
    sequence: int
    codec_id: int
    payload: bytes
    version: int = 1


class AudioFrameError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def encode_frame(frame: AudioFrame) -> bytes:
    if frame.codec_id not in {CODEC_PCM16_LE, CODEC_OPUS}:
        raise AudioFrameError("bad_codec", f"不支援 codec_id={frame.codec_id}")
    if len(frame.payload) > MAX_PAYLOAD_BYTES:
        raise AudioFrameError("payload_too_large", "音訊 payload 超過上限")
    header = struct.pack(
        ">4sBBHII",
        MAGIC,
        frame.version & 0xFF,
        frame.codec_id & 0xFF,
        0,  # reserved
        frame.stream_id & 0xFFFFFFFF,
        frame.sequence & 0xFFFFFFFF,
    )
    return header + frame.payload


def decode_frame(data: bytes) -> AudioFrame:
    if len(data) < HEADER_SIZE:
        raise AudioFrameError("too_short", "影格短於 header")
    magic, version, codec_id, _reserved, stream_id, sequence = struct.unpack(
        ">4sBBHII", data[:HEADER_SIZE]
    )
    if magic != MAGIC:
        raise AudioFrameError("bad_magic", "magic 不是 SCA1")
    if version != 1:
        raise AudioFrameError("bad_version", f"不支援 frame version={version}")
    if codec_id not in {CODEC_PCM16_LE, CODEC_OPUS}:
        raise AudioFrameError("bad_codec", f"不支援 codec_id={codec_id}")
    payload = data[HEADER_SIZE:]
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise AudioFrameError("payload_too_large", "音訊 payload 超過上限")
    return AudioFrame(
        stream_id=stream_id,
        sequence=sequence,
        codec_id=codec_id,
        payload=payload,
        version=version,
    )

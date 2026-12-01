"""裝置 WebSocket Hub：控制＋二進位音訊（Phase 2）。"""

from __future__ import annotations

import asyncio
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from app.audio_frames import AudioFrameError, decode_frame
from app.audio_pipeline import AudioPipeline
from app.protocol import (
    Envelope,
    ProtocolError,
    make_envelope,
    parse_envelope,
    validate_audio_begin,
    validate_device_inbound,
    validate_push_command,
)
from app.wake_word import WakeWordDetector

logger = logging.getLogger(__name__)


@dataclass
class DeviceSession:
    device_id: str | None = None
    session_id: str | None = None
    mode: str = "offline"
    active: bool = False
    last_heartbeat_ms: int | None = None
    websocket: WebSocket | None = None


@dataclass
class DeviceWsHub:
    """單一裝置 Companion 連線（個人版；同時只服務一個活動 session）。"""

    expected_token: str = ""
    protocol_version: int = 1
    max_text_chars: int = 160
    active_provider: str = "provider_a"
    session: DeviceSession = field(default_factory=DeviceSession)
    pipeline: AudioPipeline = field(default_factory=AudioPipeline)
    wake: WakeWordDetector = field(default_factory=WakeWordDetector)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def __post_init__(self) -> None:
        self.pipeline = AudioPipeline(active_provider=self.active_provider)

    def set_mode(self, mode: str, *, active: bool) -> None:
        self.session.mode = mode
        self.session.active = active

    def can_push_companion_ui(self) -> bool:
        return (
            self.session.active
            and self.session.mode == "companion"
            and self.session.websocket is not None
            and self.session.session_id is not None
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "device_id": self.session.device_id,
            "session_id": self.session.session_id,
            "mode": self.session.mode,
            "active": self.session.active,
            "can_push": self.can_push_companion_ui(),
            "last_heartbeat_ms": self.session.last_heartbeat_ms,
            "voice_turn_id": self.pipeline.current_turn_id,
            "wake_strategy": "touch_primary_pi_keyword_stub",
        }

    async def handle_socket(self, websocket: WebSocket, *, token: str | None) -> None:
        if not self._authorize(token):
            await websocket.close(code=4401)
            return

        await websocket.accept()
        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                if "bytes" in message and message["bytes"] is not None:
                    await self._handle_binary(websocket, message["bytes"])
                    continue
                text = message.get("text")
                if text is None:
                    continue
                import json

                raw: dict[str, Any] | None = None
                try:
                    parsed = json.loads(text)
                    if not isinstance(parsed, dict):
                        raise ProtocolError("invalid_json", "訊息必須為 object")
                    raw = parsed
                    envelope = parse_envelope(raw)
                    validate_device_inbound(envelope)
                except (ProtocolError, json.JSONDecodeError) as exc:
                    code = getattr(exc, "code", "invalid_json")
                    reply_to = raw.get("id") if isinstance(raw, dict) else None
                    await self._send(
                        websocket,
                        make_envelope("ack", {"ok": False, "reply_to": reply_to, "error": code}),
                    )
                    continue
                await self._dispatch_inbound(websocket, envelope)
        except WebSocketDisconnect:
            logger.info("device websocket disconnected")
        finally:
            await self._clear_if_current(websocket)

    def _authorize(self, token: str | None) -> bool:
        if not self.expected_token:
            return True
        if not token:
            return False
        return secrets.compare_digest(token, self.expected_token)

    async def _handle_binary(self, websocket: WebSocket, data: bytes) -> None:
        if not self.can_push_companion_ui() or self.session.websocket is not websocket:
            return
        try:
            frame = decode_frame(data)
        except AudioFrameError as exc:
            await self._send(
                websocket,
                make_envelope("ack", {"ok": False, "error": exc.code}),
            )
            return
        await self.pipeline.append_frame(frame)

    async def _dispatch_inbound(self, websocket: WebSocket, envelope: Envelope) -> None:
        if envelope.type == "hello":
            async with self._lock:
                old = self.session.websocket
                await self.pipeline.cancel(reason="session_replaced")
                self.session.device_id = str(envelope.payload["device_id"])
                self.session.session_id = secrets.token_hex(8)
                self.session.mode = str(envelope.payload.get("mode", "companion"))
                self.session.active = True
                self.session.websocket = websocket
            if old is not None and old is not websocket:
                try:
                    await old.close(code=4000)
                except Exception:  # noqa: BLE001
                    pass
            await self._send(
                websocket,
                make_envelope(
                    "hello.ok",
                    {
                        "session_id": self.session.session_id,
                        "protocol_version": self.protocol_version,
                        "settings": {
                            "max_text_chars": self.max_text_chars,
                            "audio_codec": "pcm16le",
                            "preferred_sample_rate": 24000,
                            "wake": "touch_primary",
                        },
                    },
                    msg_id=f"ack-{envelope.id}",
                ),
            )
            return

        if self.session.websocket is not websocket:
            await self._send(websocket, make_envelope("ack", {"ok": False, "reply_to": envelope.id, "error": "not_current_session"}))
            return

        if envelope.type == "device.mode":
            self.set_mode(str(envelope.payload["mode"]), active=bool(envelope.payload["active"]))
            if not self.can_push_companion_ui():
                await self.pipeline.cancel(reason="mode_change")
            await self._send(websocket, make_envelope("ack", {"ok": True, "reply_to": envelope.id}))
            return

        if envelope.type == "heartbeat":
            self.session.last_heartbeat_ms = envelope.ts_ms
            await self._send(
                websocket,
                make_envelope(
                    "heartbeat",
                    {
                        "uptime_ms": envelope.payload.get("uptime_ms", 0),
                        "state": envelope.payload.get("state", "IDLE"),
                    },
                    msg_id=f"hb-{envelope.id}",
                ),
            )
            return

        if not self.can_push_companion_ui():
            await self._send(websocket, make_envelope("ack", {"ok": False, "reply_to": envelope.id, "error": "not_companion"}))
            return

        if envelope.type == "audio.begin":
            try:
                validate_audio_begin(envelope)
            except ProtocolError as exc:
                await self._send(
                    websocket,
                    make_envelope("ack", {"ok": False, "reply_to": envelope.id, "error": exc.code}),
                )
                return
            p = envelope.payload
            turn_id = await self.pipeline.begin_uplink(
                stream_id=int(p["stream_id"]),
                sample_rate=int(p.get("sample_rate", 24000)),
                channels=int(p.get("channels", 1)),
                codec=str(p.get("codec", "pcm16le")),
                reason=str(p.get("reason", "dialogue")),
            )
            await self._send(
                websocket,
                make_envelope("ack", {"ok": True, "reply_to": envelope.id, "turn_id": turn_id}),
            )
            await self._send(websocket, make_envelope("state.set", {"state": "LISTENING"}))
            return

        if envelope.type == "audio.end":
            stream_id = int(envelope.payload.get("stream_id", -1))
            await self._send(websocket, make_envelope("ack", {"ok": True, "reply_to": envelope.id}))

            async def push_json(data: dict[str, Any]) -> None:
                if self.session.websocket is websocket and self.can_push_companion_ui():
                    await websocket.send_json(data)

            async def push_binary(data: bytes) -> None:
                if self.session.websocket is websocket and self.can_push_companion_ui():
                    await websocket.send_bytes(data)

            # 背景處理，不阻塞收包
            asyncio.create_task(self.pipeline.end_uplink(stream_id=stream_id, push_json=push_json, push_binary=push_binary))
            return

        if envelope.type in {"stop", "dialogue.cancel"}:
            raw_turn = envelope.payload.get("turn_id")
            # 空字串視為「取消當前回合」（裝置觸控 STOP 常不帶 turn_id）
            turn_id = raw_turn if isinstance(raw_turn, str) and raw_turn else None
            await self.pipeline.cancel(
                turn_id=turn_id,
                reason=str(envelope.payload.get("reason", envelope.type)),
            )
            await self._send(
                websocket,
                make_envelope("ack", {"ok": True, "reply_to": envelope.id, "scope": envelope.type}),
            )
            if self.can_push_companion_ui():
                await self._send(websocket, make_envelope("state.set", {"state": "IDLE"}))
            return

        if envelope.type == "wake.detected":
            # 觸控或關鍵字入口：僅 ack；真正收音由裝置後續 audio.begin 驅動
            await self._send(websocket, make_envelope("ack", {"ok": True, "reply_to": envelope.id}))
            return

        if envelope.type == "interaction.touch":
            await self._send(
                websocket,
                make_envelope("ack", {"ok": True, "reply_to": envelope.id, "scope": "interaction.touch"}),
            )
            return

        await self._send(websocket, make_envelope("ack", {"ok": True, "reply_to": envelope.id}))

    async def push(self, envelope: Envelope) -> dict[str, Any]:
        try:
            validate_push_command(envelope, max_text_chars=self.max_text_chars)
        except ProtocolError as exc:
            return {"ok": False, "error": exc.code, "message": exc.message}

        if envelope.type not in {"hello.ok", "heartbeat", "ack"} and not self.can_push_companion_ui():
            return {"ok": False, "error": "not_companion", "message": "無 Companion 活動會話，拒絕推送"}

        ws = self.session.websocket
        if ws is None or ws.client_state != WebSocketState.CONNECTED:
            return {"ok": False, "error": "not_connected", "message": "裝置未連線"}

        await self._send(ws, envelope)
        return {"ok": True, "id": envelope.id, "type": envelope.type}

    async def _send(self, websocket: WebSocket, envelope: Envelope) -> None:
        await websocket.send_json(envelope.to_dict())

    async def _clear_if_current(self, websocket: WebSocket) -> None:
        async with self._lock:
            if self.session.websocket is websocket:
                await self.pipeline.cancel(reason="disconnect")
                self.session.websocket = None
                self.session.active = False
                self.session.mode = "offline"
                self.session.session_id = None

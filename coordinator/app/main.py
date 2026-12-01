"""FastAPI 入口：多模型、寵物 planner、記憶（Phase 3）。"""

from __future__ import annotations

import os
import random
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Header, Query, WebSocket
from fastapi.responses import JSONResponse

from app import __version__
from app.config import Settings, load_settings
from app.device_ws import DeviceWsHub
from app.memory import MemoryService
from app.pet import load_pet_state
from app.pet_interests import INTEREST_LABELS_ZH, InterestEngine
from app.pet_planner import PetPlanner
from app.proactive_policy import ProactivePolicy
from app.protocol import make_envelope, parse_envelope
from app.providers import get_provider, provider_mode
from app.storage import Storage

_settings: Settings | None = None
_storage: Storage | None = None
_device_hub = DeviceWsHub()


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
        env_token = os.environ.get("STACKCHAN_DEVICE_TOKEN")
        if env_token is not None:
            _settings.device.token = env_token
    return _settings


def get_device_hub() -> DeviceWsHub:
    return _device_hub


def get_storage() -> Storage:
    if _storage is None:
        raise RuntimeError("storage_not_ready")
    return _storage


def _authorize_lan(x_stackchan_token: str | None) -> bool:
    settings = get_settings()
    if not settings.device.token:
        return True
    if not x_stackchan_token:
        return False
    return secrets.compare_digest(x_stackchan_token, settings.device.token)


def _sync_hub_provider() -> None:
    settings = get_settings()
    _device_hub.active_provider = settings.llm.active_provider
    _device_hub.pipeline.active_provider = settings.llm.active_provider


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _storage
    settings = get_settings()
    _device_hub.expected_token = settings.device.token
    _device_hub.max_text_chars = settings.device.max_text_chars
    _sync_hub_provider()
    _device_hub.wake.keyword_name = settings.voice.keyword_name
    _storage = Storage(settings.storage.db_path)
    try:
        yield
    finally:
        if _storage is not None:
            _storage.close()
            _storage = None


app = FastAPI(
    title="StackChan Companion Coordinator",
    version=__version__,
    lifespan=lifespan,
)


@app.get("/health")
async def health() -> dict[str, Any]:
    settings = get_settings()
    storage = _storage
    interests = storage.list_interests() if storage else {}
    modes = {name: provider_mode(name) for name in settings.llm.providers}
    return {
        "ok": True,
        "service": "stackchan-companion-coordinator",
        "version": __version__,
        "phase": 3,
        "active_llm_provider": settings.llm.active_provider,
        "providers": settings.llm.providers,
        "provider_modes": modes,
        "device": _device_hub.snapshot(),
        "interest_count": len(interests),
        "schema_version": storage.get_schema_version() if storage else None,
    }


@app.get("/api/status")
async def status(x_stackchan_token: str | None = Header(default=None)) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    settings = get_settings()
    storage = get_storage()
    pet = load_pet_state(storage)
    usage = storage.get_usage(datetime.now(ZoneInfo(settings.app.timezone)).date().isoformat())
    return JSONResponse({
        "phase": 3,
        "active_llm_provider": settings.llm.active_provider,
        "provider_mode": provider_mode(settings.llm.active_provider),
        "device": _device_hub.snapshot(),
        "pet": {
            "mood": pet.mood,
            "energy": pet.energy,
            "affinity": pet.affinity,
            "activity": pet.activity,
            "current_action": pet.current_action,
        },
        "interests": storage.list_interests(),
        "usage_today": usage,
    })


@app.get("/api/config")
async def read_config() -> JSONResponse:
    """讀取公開設定（隱藏 token）。"""
    data = get_settings().public_dict()
    if "device" in data and isinstance(data["device"], dict):
        token = data["device"].get("token", "")
        data["device"]["token_configured"] = bool(token)
        data["device"]["token"] = ""
    return JSONResponse(data)


@app.patch("/api/config")
async def patch_config(
    body: dict[str, Any],
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    """
    執行期切換安全欄位（不寫 eFuse、不刷 StackChan）。

    允許：llm.active_provider、proactivity.focus_mode
    """
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)

    settings = get_settings()
    changed: list[str] = []

    llm = body.get("llm")
    if isinstance(llm, dict) and "active_provider" in llm:
        name = str(llm["active_provider"])
        if name not in settings.llm.providers:
            return JSONResponse(
                {"ok": False, "error": "unknown_provider", "message": name},
                status_code=400,
            )
        settings.llm.active_provider = name
        _sync_hub_provider()
        changed.append("llm.active_provider")

    proactivity = body.get("proactivity")
    if isinstance(proactivity, dict) and "focus_mode" in proactivity:
        settings.proactivity.focus_mode = bool(proactivity["focus_mode"])
        changed.append("proactivity.focus_mode")

    if not changed:
        return JSONResponse({"ok": False, "error": "no_allowed_fields"}, status_code=400)

    return JSONResponse(
        {
            "ok": True,
            "changed": changed,
            "active_llm_provider": settings.llm.active_provider,
            "focus_mode": settings.proactivity.focus_mode,
        }
    )


@app.get("/api/providers/active/ping")
async def ping_active_provider(
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    settings = get_settings()
    provider = get_provider(settings.llm.active_provider, timeout_seconds=settings.llm.timeout_seconds)
    try:
        reply = await provider.generate_reply({}, "ping")
        action = await provider.choose_pet_action({"energy": 70})
    except Exception as exc:  # noqa: BLE001 — 雲端異常回可控錯誤，避免 500
        return JSONResponse(
            {
                "ok": False,
                "error": "provider_failed",
                "provider": provider.name,
                "mode": provider_mode(provider.name),
                "message": type(exc).__name__,
            },
            status_code=502,
        )
    return JSONResponse(
        {
            "ok": True,
            "provider": provider.name,
            "mode": provider_mode(provider.name),
            "reply": reply.text,
            "pet_action": action.action,
            "meta": reply.meta,
        }
    )


@app.post("/api/pet/plan")
async def plan_pet_action(
    body: dict[str, Any] | None = None,
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    """請 AI 或本機規則選擇下一個高階活動；可選擇推送到已連線 Companion。"""
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)

    settings = get_settings()
    storage = get_storage()
    body = body or {}
    prefer_ai = bool(body.get("prefer_ai", True))
    push = bool(body.get("push", False))
    seed = body.get("seed")
    rng = random.Random(int(seed)) if isinstance(seed, int) else None

    # No autonomous cloud call or delivery when the current device is unavailable/busy.
    session_id = _device_hub.session.session_id
    def available() -> bool:
        return (
            session_id is not None
            and session_id == _device_hub.session.session_id
            and _device_hub.can_push_companion_ui()
            and not _device_hub.pipeline.has_active_turn
        )

    if push and not available():
        return JSONResponse({"ok": False, "error": "not_idle_companion"}, status_code=409)

    planner = PetPlanner(
        storage,
        timezone=settings.app.timezone,
        max_pet_plans_per_day=settings.llm.max_pet_plans_per_day,
        action_min_seconds=settings.pet.action_min_seconds,
        action_max_seconds=settings.pet.action_max_seconds,
        recent_window=settings.pet.recent_activity_window,
    )
    provider = get_provider(settings.llm.active_provider, timeout_seconds=settings.llm.timeout_seconds)
    result = await planner.plan_next(provider, prefer_ai=prefer_ai, rng=rng, apply=True)
    proposal = result.proposal

    push_result: dict[str, Any] | None = None
    if push:
        # Recheck after the asynchronous provider call; never overwrite dialogue state.
        def policy() -> ProactivePolicy:
            cfg = settings.proactivity
            return ProactivePolicy(
                storage.db_path, tz=settings.app.timezone,
                quiet_start=cfg.quiet_hours.start, quiet_end=cfg.quiet_hours.end,
                focus=cfg.focus_mode, voice_max=cfg.voice_max_per_day,
                voice_interval=cfg.voice_min_interval_minutes,
                bubble_interval=cfg.bubble_min_interval_minutes,
            )

        current_policy = policy()
        quiet = current_policy.quiet(datetime.now(ZoneInfo(settings.app.timezone)))
        animation = _animation_name(proposal.action)
        if (quiet or current_policy.focus) and animation in {"walk", "look_around", "celebrate", "explore"}:
            animation = "idle"
        envelopes = [
            make_envelope(
                "animation.play",
                {
                    "name": animation,
                    "duration_ms": proposal.duration_s * 1000,
                    "loop": False,
                },
            ),
            make_envelope(
                "expression.set",
                {"name": proposal.emotion, "duration_ms": min(5000, proposal.duration_s * 1000)},
            ),
        ]
        if proposal.optional_short_line:
            envelopes.append(
                make_envelope(
                    "text.show",
                    {"text": proposal.optional_short_line[: settings.device.max_text_chars], "partial": False},
                )
            )
        push_result = {"ok": True, "sent": []}
        for env in envelopes:
            if not available():
                push_result["ok"] = False
                push_result["sent"].append({"type": env.type, "ok": False, "error": "not_idle_companion"})
                break
            current_policy = policy()
            now = datetime.now(ZoneInfo(settings.app.timezone))
            if env.type == "animation.play" and (current_policy.focus or current_policy.quiet(now)):
                if env.payload.get("name") in {"walk", "look_around", "celebrate", "explore"}:
                    env.payload["name"] = "idle"
            if env.type == "text.show":
                reason = current_policy.reserve("bubble", active=available(), busy=_device_hub.pipeline.has_active_turn, now=now)
                if reason != "ok":
                    push_result["sent"].append({"type": env.type, "ok": False, "error": reason})
                    continue
            one = await _device_hub.push(env)
            push_result["sent"].append({"type": env.type, **one})
            if not one.get("ok"):
                push_result["ok"] = False

    return JSONResponse(
        {
            "ok": True,
            "source": result.source,
            "history_id": result.history_id,
            "proposal": {
                "action": proposal.action,
                "emotion": proposal.emotion,
                "duration_s": proposal.duration_s,
                "optional_short_line": proposal.optional_short_line,
                "reason_code": proposal.reason_code,
            },
            "push": push_result,
        }
    )


@app.get("/api/pet/interests")
async def get_interests(x_stackchan_token: str | None = Header(default=None)) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    storage = get_storage()
    scores = storage.list_interests()
    return JSONResponse({"interests": scores, "labels": INTEREST_LABELS_ZH})


@app.post("/api/pet/interests/bump")
async def bump_interest(
    body: dict[str, Any],
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    """本機規則調整興趣（禁止模型直接改分；供活動完成／測試）。"""
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    interest_id = str(body.get("interest_id", ""))
    try:
        delta = int(body.get("delta", 1))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "bad_delta"}, status_code=400)
    settings = get_settings()
    engine = InterestEngine(get_storage(), timezone=settings.app.timezone)
    try:
        result = engine.bump(interest_id, delta)
    except KeyError:
        return JSONResponse({"ok": False, "error": "unknown_interest"}, status_code=400)
    return JSONResponse(
        {
            "ok": True,
            "interest_id": result.interest_id,
            "before": result.before,
            "after": result.after,
            "applied": result.applied,
            "daily_total": result.daily_total,
            "capped": result.capped,
        }
    )


@app.post("/api/pet/interests/reset")
async def reset_interests(
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    settings = get_settings()
    engine = InterestEngine(get_storage(), timezone=settings.app.timezone)
    scores = engine.reset(settings.pet.interests_initial)
    return JSONResponse({"ok": True, "interests": scores})


@app.get("/api/memories")
async def list_memories(
    limit: int = Query(default=50, ge=1, le=200),
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    service = MemoryService(get_storage())
    return JSONResponse({"memories": service.list_memories(limit=limit)})


@app.post("/api/memories")
async def add_memory(
    body: dict[str, Any],
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    summary = str(body.get("summary", "")).strip()
    if not summary:
        return JSONResponse({"ok": False, "error": "bad_summary"}, status_code=400)
    kind = str(body.get("kind", "note"))[:64]
    try:
        importance = int(body.get("importance", 1))
    except (TypeError, ValueError):
        return JSONResponse({"ok": False, "error": "bad_importance"}, status_code=400)
    item = MemoryService(get_storage()).add(kind=kind, summary=summary, importance=importance)
    return JSONResponse({"ok": True, "memory": item})


@app.delete("/api/memories/{memory_id}")
async def delete_memory(
    memory_id: int,
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    ok = MemoryService(get_storage()).delete(memory_id)
    return JSONResponse({"ok": ok}, status_code=200 if ok else 404)


@app.delete("/api/memories")
async def clear_memories(
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    deleted = MemoryService(get_storage()).clear()
    return JSONResponse({"ok": True, "deleted": deleted})


@app.websocket("/ws/device")
async def device_ws(
    websocket: WebSocket,
    token: str | None = Query(default=None),
    x_stackchan_token: str | None = Header(default=None),
) -> None:
    await _device_hub.handle_socket(websocket, token=token or x_stackchan_token)


@app.post("/api/device/push")
async def push_to_device(
    body: dict[str, Any],
    x_stackchan_token: str | None = Header(default=None),
) -> JSONResponse:
    if not _authorize_lan(x_stackchan_token):
        return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
    try:
        if "type" in body and "v" in body:
            envelope = parse_envelope(body)
        else:
            envelope = make_envelope(
                str(body.get("type", "")),
                body.get("payload") if isinstance(body.get("payload"), dict) else {},
            )
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": "bad_request", "message": str(exc)}, status_code=400)
    result = await _device_hub.push(envelope)
    status = 200 if result.get("ok") else 409
    return JSONResponse(result, status_code=status)


def _animation_name(action: str) -> str:
    """協定白名單動畫名稱；未知時退回 idle。"""
    mapping = {
        "read": "read",
        "work": "work",
        "eat": "eat",
        "walk": "walk",
        "look_around": "look_around",
        "explore": "look_around",
        "create": "create",
        "sleep": "sleep",
        "celebrate": "celebrate",
        "idle": "idle",
    }
    return mapping.get(action, "idle")


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.app.host,
        port=settings.app.port,
        log_level=settings.app.log_level.lower(),
    )


if __name__ == "__main__":
    run()

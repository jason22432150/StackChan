"""OpenAI Responses API 客戶端（Codex 等模型；httpx）。"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .base import ALLOWED_PET_ACTIONS, LlmProvider, PetActionProposal, ReplyResult
from .openai_compat import ALLOWED_EMOTIONS, _parse_json_object

logger = logging.getLogger(__name__)


class OpenAIResponsesProvider(LlmProvider):
    """
    呼叫 POST {base}/responses。

    Codex 系列模型不支援 chat/completions，必須走此路徑。
    """

    def __init__(
        self,
        *,
        name: str,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        if not api_key:
            raise ValueError("api_key 不可為空")
        self.name = name
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds

    async def _respond(self, *, instructions: str, user_input: str) -> str:
        url = f"{self._base_url}/responses"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "instructions": instructions,
            "input": user_input,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        text = _extract_output_text(data)
        if not text:
            raise RuntimeError("provider_empty_content")
        return text.strip()

    async def generate_reply(self, context: dict[str, Any], user_text: str) -> ReplyResult:
        _ = context
        instructions = (
            "你是 StackChan 桌面寵物的繁體中文語音助手。"
            "回覆簡短、溫暖、不超過 80 字，不要輸出 JSON 或指令。"
        )
        text = await self._respond(instructions=instructions, user_input=user_text[:500])
        return ReplyResult(
            text=text[:160],
            provider=self.name,
            meta={"mock": False, "model": self._model, "wire": "responses"},
        )

    async def choose_pet_action(self, context: dict[str, Any]) -> PetActionProposal:
        allowed = ", ".join(sorted(ALLOWED_PET_ACTIONS))
        emotions = ", ".join(sorted(ALLOWED_EMOTIONS))
        instructions = "只輸出合法 JSON object，不要 markdown。"
        user_input = (
            "你只能從候選活動中選一個。\n"
            f"允許 action: [{allowed}]\n"
            f"允許 emotion: [{emotions}]\n"
            "欄位: action, emotion, duration_s(30-1200), optional_short_line(可省略, ≤40字), reason_code\n"
            f"情境: {json.dumps(context, ensure_ascii=False)[:1200]}"
        )
        raw = await self._respond(instructions=instructions, user_input=user_input)
        data = _parse_json_object(raw)
        action = str(data.get("action", "")).strip()
        if action not in ALLOWED_PET_ACTIONS:
            raise ValueError(f"illegal_action:{action}")
        emotion = str(data.get("emotion", "neutral")).strip()
        if emotion not in ALLOWED_EMOTIONS:
            emotion = "neutral"
        duration = max(30, min(1200, int(data.get("duration_s", 60))))
        line = data.get("optional_short_line")
        short = line.strip()[:40] if isinstance(line, str) and line.strip() else None
        reason = str(data.get("reason_code", "codex")).strip()[:64] or "codex"
        return PetActionProposal(
            action=action,
            emotion=emotion,
            duration_s=duration,
            optional_short_line=short,
            reason_code=reason,
        )


def _extract_output_text(data: dict[str, Any]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    chunks: list[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                text = part.get("text")
                if isinstance(text, str) and text:
                    chunks.append(text)
    return "".join(chunks)

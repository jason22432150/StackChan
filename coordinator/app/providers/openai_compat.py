"""OpenAI-compatible Chat Completions 客戶端（httpx；有金鑰才連外）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .base import ALLOWED_PET_ACTIONS, LlmProvider, PetActionProposal, ReplyResult

logger = logging.getLogger(__name__)

ALLOWED_EMOTIONS = frozenset(
    {"neutral", "happy", "angry", "sad", "doubt", "sleepy", "curious", "calm", "thinking"}
)

_JSON_OBJECT_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)


class OpenAICompatProvider(LlmProvider):
    """
    Provider A/B 共用的 OpenAI-compatible 適配器。

    - 無金鑰時不應實例化（由 get_provider 回退 mock）
    - 不把 api_key 寫入回覆或日誌
    """

    def __init__(
        self,
        *,
        name: str,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 25.0,
    ) -> None:
        if not api_key:
            raise ValueError("api_key 不可為空")
        self.name = name
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout_seconds

    async def _chat(self, messages: list[dict[str, str]], *, temperature: float = 0.4) -> str:
        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("provider_bad_response") from exc
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("provider_empty_content")
        return content.strip()

    async def generate_reply(self, context: dict[str, Any], user_text: str) -> ReplyResult:
        system = (
            "你是 StackChan 桌面寵物的繁體中文語音助手。"
            "回覆簡短、溫暖、不超過 80 字，不要輸出 JSON 或指令。"
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_text[:500]},
        ]
        text = await self._chat(messages)
        return ReplyResult(
            text=text[:160],
            provider=self.name,
            meta={"mock": False, "model": self._model},
        )

    async def choose_pet_action(self, context: dict[str, Any]) -> PetActionProposal:
        allowed = ", ".join(sorted(ALLOWED_PET_ACTIONS))
        emotions = ", ".join(sorted(ALLOWED_EMOTIONS))
        prompt = (
            "你只能從候選活動中選一個，並以單一 JSON object 回覆，不要 markdown。\n"
            f"允許 action: [{allowed}]\n"
            f"允許 emotion: [{emotions}]\n"
            "欄位: action, emotion, duration_s(30-1200), optional_short_line(可省略, ≤40字), reason_code\n"
            f"情境: {json.dumps(context, ensure_ascii=False)[:1200]}"
        )
        raw = await self._chat(
            [
                {"role": "system", "content": "只輸出合法 JSON object。"},
                {"role": "user", "content": prompt},
            ],
            temperature=0.3,
        )
        data = _parse_json_object(raw)
        action = str(data.get("action", "")).strip()
        if action not in ALLOWED_PET_ACTIONS:
            raise ValueError(f"illegal_action:{action}")
        emotion = str(data.get("emotion", "neutral")).strip()
        if emotion not in ALLOWED_EMOTIONS:
            emotion = "neutral"
        duration = int(data.get("duration_s", 60))
        duration = max(30, min(1200, duration))
        line = data.get("optional_short_line")
        short: str | None = None
        if isinstance(line, str) and line.strip():
            short = line.strip()[:40]
        reason = str(data.get("reason_code", "llm")).strip()[:64] or "llm"
        return PetActionProposal(
            action=action,
            emotion=emotion,
            duration_s=duration,
            optional_short_line=short,
            reason_code=reason,
        )


def _parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        # 去掉偶發 markdown fence
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    # 嘗試從第一個 '{' 到最後一個 '}' 擷取（允許一層巢狀）
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(cleaned[start : end + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    match = _JSON_OBJECT_RE.search(cleaned)
    if not match:
        raise ValueError("provider_json_parse")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("provider_json_type")
    return data

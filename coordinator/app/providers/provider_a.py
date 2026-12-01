"""Provider A：OpenAI Chat Completions 或 Codex Responses API。"""

from __future__ import annotations

import os

from .base import LlmProvider
from .openai_compat import OpenAICompatProvider
from .responses_api import OpenAIResponsesProvider


def build_provider_a(*, timeout_seconds: float = 25.0) -> LlmProvider | None:
    """
    有金鑰則回傳真實適配器，否則 None（呼叫端改用 mock）。

    - PROVIDER_A_WIRE=responses｜chat｜auto（預設 auto）
    - auto：模型名含 codex → Responses；否則 Chat Completions
    - Codex 測試建議：OPENAI_API_KEY + PROVIDER_A_MODEL=gpt-5.1-codex-mini + PROVIDER_A_WIRE=responses
    """
    api_key = (
        os.environ.get("PROVIDER_A_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or os.environ.get("CODEX_API_KEY")
        or os.environ.get("STACKCHAN_LLM_PROVIDER_A_API_KEY")
        or ""
    ).strip()
    if not api_key:
        return None

    base_url = (
        os.environ.get("PROVIDER_A_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "https://api.openai.com/v1"
    ).strip()
    model = (
        os.environ.get("PROVIDER_A_MODEL")
        or os.environ.get("OPENAI_MODEL")
        or os.environ.get("CODEX_MODEL")
        or "gpt-4o-mini"
    ).strip()
    wire = (os.environ.get("PROVIDER_A_WIRE") or os.environ.get("OPENAI_WIRE") or "auto").strip().lower()
    use_responses = wire == "responses" or (wire == "auto" and "codex" in model.lower())

    # Codex／Responses 預設給較長 timeout（thinking）
    timeout = timeout_seconds
    if use_responses and timeout < 60:
        timeout = float(os.environ.get("STACKCHAN_LLM_TIMEOUT", "90"))

    if use_responses:
        return OpenAIResponsesProvider(
            name="provider_a",
            api_key=api_key,
            base_url=base_url,
            model=model,
            timeout_seconds=timeout,
        )
    return OpenAICompatProvider(
        name="provider_a",
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout_seconds=timeout_seconds,
    )

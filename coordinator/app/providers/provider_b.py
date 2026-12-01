"""Provider B：Gemini OpenAI-compatible 端點（或自訂 base URL）。"""

from __future__ import annotations

import os

from .openai_compat import OpenAICompatProvider


def build_provider_b(*, timeout_seconds: float = 25.0) -> OpenAICompatProvider | None:
    """有金鑰則回傳真實適配器，否則 None（呼叫端改用 mock）。"""
    api_key = (
        os.environ.get("PROVIDER_B_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
        or os.environ.get("GOOGLE_API_KEY")
        or os.environ.get("STACKCHAN_LLM_PROVIDER_B_API_KEY")
        or ""
    ).strip()
    if not api_key:
        return None
    # Google 官方 OpenAI 相容端點；也可透過 PROVIDER_B_BASE_URL 覆寫
    base_url = (
        os.environ.get("PROVIDER_B_BASE_URL")
        or "https://generativelanguage.googleapis.com/v1beta/openai/"
    ).strip()
    # 2026：2.0/2.5-flash 對新 key 已 404，預設改用 gemini-3.8-flash
    model = (os.environ.get("PROVIDER_B_MODEL") or "gemini-3.8-flash").strip()
    return OpenAICompatProvider(
        name="provider_b",
        api_key=api_key,
        base_url=base_url,
        model=model,
        timeout_seconds=timeout_seconds,
    )

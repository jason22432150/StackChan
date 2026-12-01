"""LLM Provider adapters（Phase 3：真實適配器＋無金鑰 mock）。"""

from __future__ import annotations

import logging
import os

from .base import ALLOWED_PET_ACTIONS, LlmProvider, PetActionProposal, ReplyResult
from .mock import MockProviderA, MockProviderB
from .provider_a import build_provider_a
from .provider_b import build_provider_b

logger = logging.getLogger(__name__)

__all__ = [
    "ALLOWED_PET_ACTIONS",
    "LlmProvider",
    "PetActionProposal",
    "ReplyResult",
    "MockProviderA",
    "MockProviderB",
    "get_provider",
    "provider_mode",
]


def provider_mode(name: str) -> str:
    """回傳 cloud|mock，供 /health 顯示（不洩漏金鑰）。"""
    if name == "provider_a":
        return "cloud" if build_provider_a() is not None else "mock"
    if name == "provider_b":
        return "cloud" if build_provider_b() is not None else "mock"
    return "unknown"


def get_provider(name: str, *, timeout_seconds: float | None = None) -> LlmProvider:
    """
    依設定名稱取得 Provider。

    - 有對應環境變數金鑰 → 真實 OpenAI-compatible 適配器
    - 無金鑰 → mock（可測、不連外）
    """
    timeout = float(timeout_seconds if timeout_seconds is not None else os.environ.get("STACKCHAN_LLM_TIMEOUT", "25"))
    if name == "provider_a":
        real = build_provider_a(timeout_seconds=timeout)
        if real is not None:
            return real
        logger.info("provider_a 無金鑰，使用 mock")
        return MockProviderA()
    if name == "provider_b":
        real = build_provider_b(timeout_seconds=timeout)
        if real is not None:
            return real
        logger.info("provider_b 無金鑰，使用 mock")
        return MockProviderB()
    raise KeyError(f"未知 LLM provider: {name}")

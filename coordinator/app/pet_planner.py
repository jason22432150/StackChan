"""AI 高階活動選擇 + 白名單驗證 + 本機加權 fallback（Phase 3）。"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.pet_interests import ACTION_TO_INTEREST
from app.providers.base import ALLOWED_PET_ACTIONS, LlmProvider, PetActionProposal
from app.providers.openai_compat import ALLOWED_EMOTIONS
from app.storage import Storage

logger = logging.getLogger(__name__)

# 離線／超額時可選的日常活動（不含 celebrate 以免 fallback 過於吵鬧）
LOCAL_CANDIDATES = ("idle", "sleep", "read", "work", "eat", "walk", "look_around", "create")


@dataclass(frozen=True)
class PlanResult:
    proposal: PetActionProposal
    source: str  # "ai" | "local_fallback" | "quota_fallback" | "offline_fallback"
    history_id: int | None = None


def validate_proposal(
    proposal: PetActionProposal,
    *,
    min_seconds: int = 30,
    max_seconds: int = 1200,
) -> PetActionProposal | None:
    """拒絕非法 action／emotion／duration；回傳夾值後的合法提案。"""
    if proposal.action not in ALLOWED_PET_ACTIONS:
        return None
    emotion = proposal.emotion if proposal.emotion in ALLOWED_EMOTIONS else "neutral"
    duration = max(min_seconds, min(max_seconds, int(proposal.duration_s)))
    line = proposal.optional_short_line
    if line is not None:
        line = line.strip()[:40] or None
    reason = (proposal.reason_code or "unknown")[:64]
    return PetActionProposal(
        action=proposal.action,
        emotion=emotion,
        duration_s=duration,
        optional_short_line=line,
        reason_code=reason,
    )


def local_weighted_choose(
    *,
    interests: dict[str, int],
    energy: int,
    recent: list[str],
    rng: random.Random | None = None,
) -> PetActionProposal:
    """
    本機加權選擇（可 seed 測試）。

    weight ≈ 1 + interest/20 + novelty + energy 修正；低精力提高 sleep。
    """
    rng = rng or random.Random()
    recent_set = set(recent[:8])
    weights: list[tuple[str, float]] = []
    for action in LOCAL_CANDIDATES:
        if action == "sleep":
            w = 2.0 + max(0, (40 - energy) / 10.0)
        elif action == "idle":
            w = 1.2
        else:
            interest_id = ACTION_TO_INTEREST.get(action)
            score = interests.get(interest_id, 50) if interest_id else 50
            novelty = 1.5 if action not in recent_set else 0.35
            energy_mod = 0.5 if energy < 35 and action in {"work", "create"} else 1.0
            w = (1.0 + score / 20.0 + novelty) * energy_mod
        weights.append((action, max(0.05, w)))

    total = sum(w for _, w in weights)
    pick = rng.uniform(0, total)
    acc = 0.0
    chosen = weights[-1][0]
    for action, w in weights:
        acc += w
        if pick <= acc:
            chosen = action
            break

    emotion = "sleepy" if chosen == "sleep" else ("curious" if chosen == "read" else "calm")
    if energy < 30:
        emotion = "sleepy"
    return PetActionProposal(
        action=chosen,
        emotion=emotion,
        duration_s=90 if chosen != "sleep" else 180,
        optional_short_line=None,
        reason_code="local_weighted",
    )


class PetPlanner:
    """結合雲端 LLM 與本機 fallback 的活動規劃器。"""

    def __init__(
        self,
        storage: Storage,
        *,
        timezone: str = "Asia/Taipei",
        max_pet_plans_per_day: int = 48,
        action_min_seconds: int = 30,
        action_max_seconds: int = 1200,
        recent_window: int = 20,
    ) -> None:
        self.storage = storage
        self.timezone = timezone
        self.max_pet_plans_per_day = max_pet_plans_per_day
        self.action_min_seconds = action_min_seconds
        self.action_max_seconds = action_max_seconds
        self.recent_window = recent_window

    def _today(self) -> str:
        return datetime.now(ZoneInfo(self.timezone)).date().isoformat()

    def build_context(self) -> dict[str, Any]:
        state = self.storage.get_pet_state()
        interests = self.storage.list_interests()
        recent = self.storage.recent_actions(self.recent_window)
        return {
            "mood": state.get("mood", 50),
            "energy": state.get("energy", 70),
            "affinity": state.get("affinity", 50),
            "activity": state.get("activity", 50),
            "current_action": state.get("current_action", "idle"),
            "interests": interests,
            "recent_actions": recent,
            "candidates": list(ALLOWED_PET_ACTIONS),
        }

    async def plan_next(
        self,
        provider: LlmProvider,
        *,
        prefer_ai: bool = True,
        rng: random.Random | None = None,
        apply: bool = True,
    ) -> PlanResult:
        context = self.build_context()
        usage = self.storage.get_usage(self._today())
        over_quota = usage["pet_plans"] >= self.max_pet_plans_per_day

        proposal: PetActionProposal | None = None
        source = "local_fallback"

        if prefer_ai and not over_quota:
            try:
                # Count attempts, including failures and invalid outputs, before awaiting cloud.
                # Mock providers never consume cloud quota.
                if not getattr(provider, "is_mock", False):
                    self.storage.increment_usage(self._today(), pet_plans=1)
                raw = await provider.choose_pet_action(context)
                proposal = validate_proposal(
                    raw,
                    min_seconds=self.action_min_seconds,
                    max_seconds=self.action_max_seconds,
                )
                if proposal is None:
                    logger.warning("AI 提案未通過白名單，改用 local fallback")
                    source = "local_fallback"
                else:
                    source = "ai"
            except Exception as exc:  # noqa: BLE001 — 雲端失敗必須可回退
                logger.warning("AI choose_pet_action 失敗（%s），改用 local fallback", type(exc).__name__)
                source = "offline_fallback"
                proposal = None
        elif over_quota:
            source = "quota_fallback"

        if proposal is None:
            proposal = local_weighted_choose(
                interests=context["interests"],
                energy=int(context["energy"]),
                recent=list(context["recent_actions"]),
                rng=rng,
            )
            proposal = validate_proposal(
                proposal,
                min_seconds=self.action_min_seconds,
                max_seconds=self.action_max_seconds,
            )
            assert proposal is not None

        history_id: int | None = None
        if apply:
            interest_id = ACTION_TO_INTEREST.get(proposal.action)
            history_id = self.storage.record_activity_start(proposal.action, interest_id)
            self.storage.update_pet_state(current_action=proposal.action)

        return PlanResult(proposal=proposal, source=source, history_id=history_id)

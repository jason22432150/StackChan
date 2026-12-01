"""五類興趣：漸進更新、單日上限、緩慢回歸（Phase 3）。

LLM 不得直接寫分數；僅本機規則／活動完成事件可呼叫 bump。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.storage import INTEREST_IDS, Storage

INTEREST_LABELS_ZH = {
    "reading": "閱讀",
    "coding": "研究與工作",
    "food": "美食",
    "exploration": "探索",
    "creative": "藝術與創作",
}

ACTION_TO_INTEREST = {
    "read": "reading",
    "work": "coding",
    "eat": "food",
    "walk": "exploration",
    "look_around": "exploration",
    "explore": "exploration",
    "create": "creative",
}

DEFAULT_DAILY_CAP = 5
DEFAULT_ACTIVITY_BUMP = 1
DEFAULT_POSITIVE_BUMP = 2


def clamp_score(score: int) -> int:
    return max(0, min(100, int(score)))


def default_interests(initial: int = 50) -> dict[str, int]:
    value = clamp_score(initial)
    return {interest_id: value for interest_id in INTEREST_IDS}


@dataclass(frozen=True)
class InterestBumpResult:
    interest_id: str
    before: int
    after: int
    applied: int
    daily_total: int
    capped: bool


class InterestEngine:
    """興趣分數引擎；單日同一興趣上升量有上限。"""

    def __init__(
        self,
        storage: Storage,
        *,
        timezone: str = "Asia/Taipei",
        daily_cap: int = DEFAULT_DAILY_CAP,
    ) -> None:
        self.storage = storage
        self.timezone = timezone
        self.daily_cap = daily_cap

    def _today(self, now: datetime | None = None) -> str:
        tz = ZoneInfo(self.timezone)
        current = now.astimezone(tz) if now else datetime.now(tz)
        return current.date().isoformat()

    def bump(
        self,
        interest_id: str,
        delta: int,
        *,
        now: datetime | None = None,
    ) -> InterestBumpResult:
        if interest_id not in INTEREST_IDS:
            raise KeyError(f"unknown_interest:{interest_id}")
        if delta == 0:
            scores = self.storage.list_interests()
            score = scores.get(interest_id, 50)
            return InterestBumpResult(interest_id, score, score, 0, 0, False)

        day = self._today(now)
        scores = self.storage.list_interests()
        before = scores.get(interest_id, 50)
        used = self.storage.get_interest_daily_delta(day, interest_id)

        if delta > 0:
            room = max(0, self.daily_cap - used)
            applied = min(delta, room)
            capped = applied < delta
        else:
            applied = delta  # 下降不受單日上限限制（僅夾值）
            capped = False

        after = clamp_score(before + applied)
        applied_actual = after - before
        if applied_actual != 0:
            self.storage.set_interest_score(interest_id, after)
            if applied_actual > 0:
                self.storage.add_interest_daily_delta(day, interest_id, applied_actual)

        return InterestBumpResult(
            interest_id=interest_id,
            before=before,
            after=after,
            applied=applied_actual,
            daily_total=used + max(0, applied_actual),
            capped=capped,
        )

    def on_activity_completed(self, action: str, *, positive: bool = False) -> InterestBumpResult | None:
        interest_id = ACTION_TO_INTEREST.get(action)
        if interest_id is None:
            return None
        delta = DEFAULT_POSITIVE_BUMP if positive else DEFAULT_ACTIVITY_BUMP
        return self.bump(interest_id, delta)

    def regress_toward_neutral(self, *, max_step: int = 1) -> dict[str, int]:
        """長期未出現興趣緩慢往 50 回歸（每次最多 max_step）。"""
        scores = self.storage.list_interests()
        for interest_id, score in scores.items():
            if score == 50:
                continue
            if score > 50:
                self.storage.set_interest_score(interest_id, score - min(max_step, score - 50))
            else:
                self.storage.set_interest_score(interest_id, score + min(max_step, 50 - score))
        return self.storage.list_interests()

    def reset(self, initial: int = 50) -> dict[str, int]:
        return self.storage.reset_interests(initial)

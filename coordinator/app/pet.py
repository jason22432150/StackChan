"""寵物狀態模組（Phase 3：與 Storage 同步）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.storage import Storage


@dataclass
class PetState:
    mood: int = 50
    energy: int = 70
    affinity: int = 50
    activity: int = 50
    current_action: str = "idle"

    def clamp(self) -> None:
        for name in ("mood", "energy", "affinity", "activity"):
            value = getattr(self, name)
            setattr(self, name, max(0, min(100, int(value))))

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> PetState:
        state = cls(
            mood=int(row.get("mood", 50)),
            energy=int(row.get("energy", 70)),
            affinity=int(row.get("affinity", 50)),
            activity=int(row.get("activity", 50)),
            current_action=str(row.get("current_action", "idle")),
        )
        state.clamp()
        return state


def load_pet_state(storage: Storage) -> PetState:
    return PetState.from_row(storage.get_pet_state())

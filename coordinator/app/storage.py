"""SQLite 持久化（Phase 3：狀態／興趣／記憶／用量）。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2

INTEREST_IDS = ("reading", "coding", "food", "exploration", "creative")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
  version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pet_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  mood INTEGER NOT NULL DEFAULT 50 CHECK (mood BETWEEN 0 AND 100),
  energy INTEGER NOT NULL DEFAULT 70 CHECK (energy BETWEEN 0 AND 100),
  affinity INTEGER NOT NULL DEFAULT 50 CHECK (affinity BETWEEN 0 AND 100),
  activity INTEGER NOT NULL DEFAULT 50 CHECK (activity BETWEEN 0 AND 100),
  current_action TEXT NOT NULL DEFAULT 'idle',
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pet_interests (
  interest_id TEXT PRIMARY KEY,
  score INTEGER NOT NULL DEFAULT 50 CHECK (score BETWEEN 0 AND 100),
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pet_activity_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,
  interest_id TEXT,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  interrupted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS user_preferences (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  summary TEXT NOT NULL,
  importance INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS proactive_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  decision TEXT NOT NULL,
  reason TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_events (
  event_id TEXT PRIMARY KEY,
  source TEXT NOT NULL,
  status TEXT NOT NULL,
  title TEXT,
  summary TEXT,
  confidence TEXT NOT NULL DEFAULT 'unverified',
  created_at TEXT NOT NULL,
  read_at TEXT
);
CREATE TABLE IF NOT EXISTS llm_usage_daily (
  day TEXT PRIMARY KEY,
  pet_plans INTEGER NOT NULL DEFAULT 0,
  replies INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS interest_daily_deltas (
  day TEXT NOT NULL,
  interest_id TEXT NOT NULL,
  delta INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, interest_id)
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Storage:
    """SQLite 存取層；升級時保留既有寵物資料。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self.initialize()

    def close(self) -> None:
        self._conn.close()

    def initialize(self) -> None:
        self._conn.executescript(SCHEMA_SQL)
        row = self._conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        if row is None:
            self._conn.execute("INSERT INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        else:
            current = int(row["version"])
            if current < SCHEMA_VERSION:
                self._conn.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION,))
        now = utc_now_iso()
        existing = self._conn.execute("SELECT id FROM pet_state WHERE id = 1").fetchone()
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO pet_state(id, mood, energy, affinity, activity, current_action, updated_at)
                VALUES (1, 50, 70, 50, 50, 'idle', ?)
                """,
                (now,),
            )
        for interest_id in INTEREST_IDS:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO pet_interests(interest_id, score, updated_at)
                VALUES (?, 50, ?)
                """,
                (interest_id, now),
            )
        self._conn.commit()

    def get_schema_version(self) -> int:
        row = self._conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
        return int(row["version"]) if row else 0

    # --- pet state ---
    def get_pet_state(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM pet_state WHERE id = 1").fetchone()
        if row is None:
            return {}
        return {k: row[k] for k in row.keys()}

    def update_pet_state(
        self,
        *,
        mood: int | None = None,
        energy: int | None = None,
        affinity: int | None = None,
        activity: int | None = None,
        current_action: str | None = None,
    ) -> dict[str, Any]:
        state = self.get_pet_state()
        if not state:
            raise RuntimeError("pet_state_missing")
        next_vals = {
            "mood": _clamp(mood if mood is not None else state["mood"]),
            "energy": _clamp(energy if energy is not None else state["energy"]),
            "affinity": _clamp(affinity if affinity is not None else state["affinity"]),
            "activity": _clamp(activity if activity is not None else state["activity"]),
            "current_action": current_action if current_action is not None else state["current_action"],
            "updated_at": utc_now_iso(),
        }
        self._conn.execute(
            """
            UPDATE pet_state
            SET mood=?, energy=?, affinity=?, activity=?, current_action=?, updated_at=?
            WHERE id=1
            """,
            (
                next_vals["mood"],
                next_vals["energy"],
                next_vals["affinity"],
                next_vals["activity"],
                next_vals["current_action"],
                next_vals["updated_at"],
            ),
        )
        self._conn.commit()
        return self.get_pet_state()

    # --- interests ---
    def list_interests(self) -> dict[str, int]:
        rows = self._conn.execute("SELECT interest_id, score FROM pet_interests").fetchall()
        return {str(r["interest_id"]): int(r["score"]) for r in rows}

    def set_interest_score(self, interest_id: str, score: int) -> None:
        if interest_id not in INTEREST_IDS:
            raise KeyError(f"unknown_interest:{interest_id}")
        self._conn.execute(
            "UPDATE pet_interests SET score=?, updated_at=? WHERE interest_id=?",
            (_clamp(score), utc_now_iso(), interest_id),
        )
        self._conn.commit()

    def reset_interests(self, initial: int = 50) -> dict[str, int]:
        now = utc_now_iso()
        value = _clamp(initial)
        for interest_id in INTEREST_IDS:
            self._conn.execute(
                "UPDATE pet_interests SET score=?, updated_at=? WHERE interest_id=?",
                (value, now, interest_id),
            )
        self._conn.execute("DELETE FROM interest_daily_deltas")
        self._conn.commit()
        return self.list_interests()

    def get_interest_daily_delta(self, day: str, interest_id: str) -> int:
        row = self._conn.execute(
            "SELECT delta FROM interest_daily_deltas WHERE day=? AND interest_id=?",
            (day, interest_id),
        ).fetchone()
        return int(row["delta"]) if row else 0

    def add_interest_daily_delta(self, day: str, interest_id: str, applied: int) -> None:
        self._conn.execute(
            """
            INSERT INTO interest_daily_deltas(day, interest_id, delta)
            VALUES (?, ?, ?)
            ON CONFLICT(day, interest_id) DO UPDATE SET delta = delta + excluded.delta
            """,
            (day, interest_id, applied),
        )
        self._conn.commit()

    # --- activity history ---
    def record_activity_start(self, action: str, interest_id: str | None) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO pet_activity_history(action, interest_id, started_at, interrupted)
            VALUES (?, ?, ?, 0)
            """,
            (action, interest_id, utc_now_iso()),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def finish_activity(self, history_id: int, *, interrupted: bool = False) -> None:
        self._conn.execute(
            "UPDATE pet_activity_history SET ended_at=?, interrupted=? WHERE id=?",
            (utc_now_iso(), 1 if interrupted else 0, history_id),
        )
        self._conn.commit()

    def recent_actions(self, limit: int = 20) -> list[str]:
        rows = self._conn.execute(
            "SELECT action FROM pet_activity_history ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [str(r["action"]) for r in rows]

    # --- preferences ---
    def get_preference(self, key: str) -> Any | None:
        row = self._conn.execute(
            "SELECT value_json FROM user_preferences WHERE key=?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return json.loads(str(row["value_json"]))

    def set_preference(self, key: str, value: Any) -> None:
        self._conn.execute(
            """
            INSERT INTO user_preferences(key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
            """,
            (key, json.dumps(value, ensure_ascii=False), utc_now_iso()),
        )
        self._conn.commit()

    # --- memories ---
    def add_memory(self, *, kind: str, summary: str, importance: int = 1) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO memories(kind, summary, importance, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (kind[:64], summary[:500], max(1, min(5, int(importance))), utc_now_iso()),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def list_memories(self, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id, kind, summary, importance, created_at FROM memories ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [{k: r[k] for k in r.keys()} for r in rows]

    def delete_memory(self, memory_id: int) -> bool:
        cur = self._conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        self._conn.commit()
        return cur.rowcount > 0

    def clear_memories(self) -> int:
        cur = self._conn.execute("DELETE FROM memories")
        self._conn.commit()
        return int(cur.rowcount)

    # --- LLM usage ---
    def get_usage(self, day: str) -> dict[str, int]:
        row = self._conn.execute(
            "SELECT pet_plans, replies FROM llm_usage_daily WHERE day=?",
            (day,),
        ).fetchone()
        if row is None:
            return {"pet_plans": 0, "replies": 0}
        return {"pet_plans": int(row["pet_plans"]), "replies": int(row["replies"])}

    def increment_usage(self, day: str, *, pet_plans: int = 0, replies: int = 0) -> dict[str, int]:
        self._conn.execute(
            """
            INSERT INTO llm_usage_daily(day, pet_plans, replies)
            VALUES (?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET
              pet_plans = pet_plans + excluded.pet_plans,
              replies = replies + excluded.replies
            """,
            (day, pet_plans, replies),
        )
        self._conn.commit()
        return self.get_usage(day)


def _clamp(value: int) -> int:
    return max(0, min(100, int(value)))

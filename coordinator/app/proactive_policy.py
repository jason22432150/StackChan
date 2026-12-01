"""Phase 4: persistent, fail-closed reservations for unsolicited interactions."""
from __future__ import annotations

import sqlite3
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


class ProactivePolicy:
    def __init__(self, db_path, *, tz="Asia/Taipei", quiet_start="23:00",
                 quiet_end="08:00", focus=False, voice_max=3,
                 voice_interval=90, bubble_interval=20):
        self.db_path = db_path
        self.tz = ZoneInfo(tz)
        self.start = time.fromisoformat(quiet_start)
        self.end = time.fromisoformat(quiet_end)
        self.focus = focus
        self.voice_max = max(0, voice_max)
        self.voice_interval = max(0, voice_interval)
        self.bubble_interval = max(0, bubble_interval)

    def quiet(self, now):
        t = now.astimezone(self.tz).time()
        if self.start <= self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end

    def reason(self, kind, *, active, busy, now, tts_ready=False, budget_ok=False):
        if kind not in {"activity", "bubble", "voice"}:
            raise ValueError("unknown interaction kind")
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("timezone-aware timestamp required")
        if not active:
            return "not_companion"
        if busy:
            return "user_busy"
        if kind == "activity":
            return "ok"
        if self.focus:
            return "focus_mode"
        if self.quiet(now):
            return "quiet_hours"
        if kind == "voice":
            if not tts_ready:
                return "tts_unavailable"
            if not budget_ok:
                return "budget_unavailable"
        return "ok"

    def reserve(self, kind, *, active, busy, now=None, tts_ready=False, budget_ok=False):
        """Atomically reserve quota; a failed delivery still consumes it conservatively.

        The existing proactive_log table is reused; no destructive migration.
        A reservation is NOT evidence of playback or delivery.
        """
        now = now if now is not None else datetime.now(timezone.utc)
        reason = self.reason(kind, active=active, busy=busy, now=now,
                             tts_ready=tts_ready, budget_ok=budget_ok)
        stamp = now.astimezone(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as db:
            db.execute("BEGIN IMMEDIATE")
            if reason == "ok" and kind in {"voice", "bubble"}:
                rows = db.execute(
                    "SELECT created_at FROM proactive_log WHERE kind=? AND decision='reserved'",
                    (kind,),
                ).fetchall()
                times = [datetime.fromisoformat(row[0]) for row in rows]
                if kind == "voice" and sum(t.astimezone(self.tz).date() == now.astimezone(self.tz).date() for t in times) >= self.voice_max:
                    reason = "daily_limit"
                interval = self.voice_interval if kind == "voice" else self.bubble_interval
                if reason == "ok" and times and now - max(times) < timedelta(minutes=interval):
                    reason = "min_interval"
            db.execute("INSERT INTO proactive_log(kind,decision,reason,created_at) VALUES (?,?,?,?)",
                       (kind, "reserved" if reason == "ok" else "denied", reason, stamp))
        return reason

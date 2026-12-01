import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

try:
    from app.proactive_policy import ProactivePolicy
except ModuleNotFoundError:
    from proactive_policy import ProactivePolicy


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "test.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE proactive_log (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, decision TEXT NOT NULL, reason TEXT, created_at TEXT NOT NULL)")
    return path


def at(hour, minute=0, day=20):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo("Asia/Taipei"))


def voice(policy, now, **overrides):
    args = dict(active=True, busy=False, tts_ready=True, budget_ok=True, now=now)
    args.update(overrides)
    return policy.reserve("voice", **args)


@pytest.mark.parametrize("when", [at(23), at(0), at(7, 59)])
def test_quiet_hours(db, when):
    assert voice(ProactivePolicy(db), when) == "quiet_hours"


def test_boundary_and_focus(db):
    assert voice(ProactivePolicy(db, focus=True), at(8)) == "focus_mode"
    assert voice(ProactivePolicy(db), at(8)) == "ok"


@pytest.mark.parametrize("changes,reason", [({"active": False}, "not_companion"), ({"busy": True}, "user_busy"), ({"tts_ready": False}, "tts_unavailable"), ({"budget_ok": False}, "budget_unavailable")])
def test_voice_denied(db, changes, reason):
    assert voice(ProactivePolicy(db), at(12), **changes) == reason


def test_persistence_daily_limit_and_interval(db):
    p = ProactivePolicy(db)
    assert voice(p, at(8)) == "ok"
    assert voice(ProactivePolicy(db), at(9, 29)) == "min_interval"
    assert voice(p, at(9, 30)) == "ok"
    assert voice(p, at(11)) == "ok"
    assert voice(p, at(13)) == "daily_limit"
    assert voice(ProactivePolicy(db), at(8, day=21)) == "ok"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM proactive_log WHERE decision='reserved'").fetchone()[0] == 4


def test_bubble_separate_from_voice(db):
    p = ProactivePolicy(db)
    assert p.reserve("bubble", active=True, busy=False, now=at(12)) == "ok"
    assert p.reserve("bubble", active=True, busy=False, now=at(12, 19)) == "min_interval"
    assert p.reserve("bubble", active=True, busy=False, now=at(12, 20)) == "ok"
    assert voice(p, at(12, 20)) == "ok"


def test_activity_is_silent_only_by_caller(db):
    p = ProactivePolicy(db, focus=True)
    assert p.reserve("activity", active=True, busy=False, now=at(23)) == "ok"
    assert p.reserve("bubble", active=True, busy=False, now=at(23)) == "focus_mode"
    assert p.reserve("activity", active=True, busy=True, now=at(23)) == "user_busy"


def test_zero_quota_and_naive_time(db):
    assert voice(ProactivePolicy(db, voice_max=0), at(12)) == "daily_limit"
    with pytest.raises(ValueError):
        voice(ProactivePolicy(db), datetime(2026, 11, 20, 12))

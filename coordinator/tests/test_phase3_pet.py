"""Phase 3：興趣、planner、記憶、模型切換。"""

from __future__ import annotations

import random

import pytest

from app.pet_interests import InterestEngine
from app.pet_planner import PetPlanner, local_weighted_choose, validate_proposal
from app.providers.base import PetActionProposal
from app.storage import Storage


def test_interest_daily_cap(tmp_path):
    storage = Storage(tmp_path / "i.db")
    try:
        engine = InterestEngine(storage, daily_cap=5)
        r1 = engine.bump("reading", 3)
        assert r1.after == 53 and not r1.capped
        r2 = engine.bump("reading", 3)
        assert r2.applied == 2 and r2.after == 55 and r2.capped
        r3 = engine.bump("reading", 2)
        assert r3.applied == 0 and r3.capped
    finally:
        storage.close()


def test_interest_reset(tmp_path):
    storage = Storage(tmp_path / "r.db")
    try:
        engine = InterestEngine(storage)
        engine.bump("food", 4)
        scores = engine.reset(50)
        assert scores["food"] == 50
    finally:
        storage.close()


def test_validate_rejects_illegal_action():
    bad = PetActionProposal(action="hack_gpio", emotion="happy", duration_s=60)
    assert validate_proposal(bad) is None
    good = PetActionProposal(action="read", emotion="curious", duration_s=99999)
    ok = validate_proposal(good)
    assert ok is not None
    assert ok.duration_s == 1200


def test_local_weighted_deterministic_seed():
    interests = {k: 50 for k in ("reading", "coding", "food", "exploration", "creative")}
    interests["reading"] = 90
    a = local_weighted_choose(interests=interests, energy=70, recent=[], rng=random.Random(7))
    b = local_weighted_choose(interests=interests, energy=70, recent=[], rng=random.Random(7))
    assert a.action == b.action
    assert a.action in {"idle", "sleep", "read", "work", "eat", "walk", "look_around", "create"}


@pytest.mark.asyncio
async def test_planner_ai_then_quota_fallback(tmp_path):
    storage = Storage(tmp_path / "p.db")

    class Cloudish:
        name = "provider_a"
        is_mock = False

        async def generate_reply(self, context, user_text):  # noqa: ANN001
            return None

        async def choose_pet_action(self, context):  # noqa: ANN001
            return PetActionProposal(action="read", emotion="curious", duration_s=60, reason_code="cloud")

    try:
        planner = PetPlanner(storage, max_pet_plans_per_day=1)
        first = await planner.plan_next(Cloudish(), prefer_ai=True, rng=random.Random(1))  # type: ignore[arg-type]
        assert first.source == "ai"
        second = await planner.plan_next(Cloudish(), prefer_ai=True, rng=random.Random(2))  # type: ignore[arg-type]
        assert second.source == "quota_fallback"
    finally:
        storage.close()


@pytest.mark.asyncio
async def test_planner_offline_fallback_on_provider_error(tmp_path):
    storage = Storage(tmp_path / "o.db")

    class Boom:
        name = "boom"

        async def generate_reply(self, context, user_text):  # noqa: ANN001
            raise RuntimeError("nope")

        async def choose_pet_action(self, context):  # noqa: ANN001
            raise RuntimeError("cloud_down")

    try:
        planner = PetPlanner(storage)
        result = await planner.plan_next(Boom(), prefer_ai=True, rng=random.Random(3))  # type: ignore[arg-type]
        assert result.source == "offline_fallback"
        assert result.proposal.action
    finally:
        storage.close()


def test_config_switch_and_memories_api(client):
    r = client.patch("/api/config", json={"llm": {"active_provider": "provider_b"}})
    assert r.status_code == 200
    assert r.json()["active_llm_provider"] == "provider_b"

    bad = client.patch("/api/config", json={"llm": {"active_provider": "nope"}})
    assert bad.status_code == 400

    # 切回 A
    client.patch("/api/config", json={"llm": {"active_provider": "provider_a"}})

    add = client.post("/api/memories", json={"kind": "note", "summary": "喜歡安靜"})
    assert add.status_code == 200
    mid = add.json()["memory"]["id"]
    listed = client.get("/api/memories")
    assert any(m["id"] == mid for m in listed.json()["memories"])
    deleted = client.delete(f"/api/memories/{mid}")
    assert deleted.status_code == 200
    cleared = client.delete("/api/memories")
    assert cleared.status_code == 200


def test_pet_plan_and_interest_endpoints(client):
    plan = client.post("/api/pet/plan", json={"prefer_ai": True, "push": False, "seed": 11})
    assert plan.status_code == 200
    body = plan.json()
    assert body["ok"] is True
    assert body["proposal"]["action"]
    assert body["source"] in {"ai", "local_fallback", "quota_fallback", "offline_fallback"}

    bump = client.post("/api/pet/interests/bump", json={"interest_id": "creative", "delta": 2})
    assert bump.status_code == 200
    assert bump.json()["after"] == 52

    interests = client.get("/api/pet/interests")
    assert interests.json()["interests"]["creative"] == 52

    status = client.get("/api/status")
    assert status.status_code == 200
    assert status.json()["phase"] == 3

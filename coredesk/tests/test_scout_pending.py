"""New GeckoTerminal pools wait until old enough; trending is fetched once a minute."""
import asyncio
import dataclasses
from datetime import datetime, timezone

from desk import scout
from desk.config import CONFIG
from desk.sources import geckoterminal


def _pool(mint, created=None):
    attrs = {"pool_created_at": created} if created else {}
    return {"attributes": attrs,
            "relationships": {"base_token": {"data": {"id": f"solana_{mint}"}}}}


def _reset():
    scout.PENDING.clear()
    scout.PENDING_SOURCE.clear()
    scout.TRENDING_RANK.clear()
    scout._trending_state.update(last=0.0, turn=0)
    scout._new_pools_state.update(last=0.0)


def _fakes(monkeypatch, new, trending, calls):
    async def fake_new():
        calls.append("new")
        return new

    async def fake_trending(duration="1h"):
        calls.append(f"trending:{duration}")
        return trending

    async def fake_enrich(mints, source):
        calls.append((source, list(mints)))
        return []

    monkeypatch.setattr(geckoterminal, "new_pools", fake_new)
    monkeypatch.setattr(geckoterminal, "trending_pools", fake_trending)
    monkeypatch.setattr(scout, "enrich", fake_enrich)


def test_new_pools_wait_in_pending_with_their_creation_time(monkeypatch):
    _reset()
    calls = []
    now = 1_800_000_000.0
    created = datetime.fromtimestamp(now - 120, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    _fakes(monkeypatch, [_pool("A", created), _pool("B")], [], calls)
    asyncio.run(scout.poll_once(now))
    assert scout.PENDING["A"][0] == now - 120 and scout.PENDING["B"][0] == now
    assert scout.PENDING_SOURCE["A"] == scout.NEW_POOL
    assert ("geckoterminal_new", ["A"]) not in calls       # not looked up while too young


def test_trending_once_a_minute_alternating(monkeypatch):
    _reset()
    calls = []
    _fakes(monkeypatch, [], [_pool("T")], calls)
    t0 = 1_800_000_000.0
    asyncio.run(scout.poll_once(t0))
    asyncio.run(scout.poll_once(t0 + 20))                  # within the minute: no trending call
    asyncio.run(scout.poll_once(t0 + 61))
    assert [c for c in calls if isinstance(c, str) and c.startswith("trending")] == \
        ["trending:5m", "trending:1h"]
    assert ("geckoterminal", ["T"]) in calls and scout.TRENDING_RANK == {"T": 1}


def test_due_new_pool_is_looked_up_under_its_own_source(monkeypatch, good):
    _reset()
    seen = []

    async def fake_enrich(mints, source):
        seen.append((source, list(mints)))
        return [dataclasses.replace(good, mint=m) for m in mints]

    monkeypatch.setattr(scout, "enrich", fake_enrich)
    import time
    scout.add_pending("P", scout.NEW_POOL, time.time() - CONFIG.min_age_seconds - 1)
    found = asyncio.run(scout.drain_migrations(asyncio.Queue()))
    assert seen == [(scout.NEW_POOL, ["P"])] and [c.mint for c in found] == ["P"]
    assert "P" not in scout.PENDING and "P" not in scout.PENDING_SOURCE


def test_new_pools_given_up_sooner_than_migrations():
    _reset()
    now = 1_800_000_000.0
    age = scout.NEW_POOL_GIVE_UP_SECONDS + 1
    scout.add_pending("NEWP", scout.NEW_POOL, now - age)
    scout.add_pending("MIG", scout.MIGRATION, now - age)
    scout.due_migrations(now)
    assert "NEWP" not in scout.PENDING and "MIG" in scout.PENDING


def test_never_checked_mints_go_first():
    _reset()
    now = 1_800_000_000.0
    old = now - CONFIG.min_age_seconds - 1
    scout.add_pending("CHECKED", scout.MIGRATION, old)
    scout.PENDING["CHECKED"][1] = now - scout.PENDING_RECHECK_SECONDS - 1
    scout.add_pending("FRESH", scout.NEW_POOL, old)
    assert scout.due_migrations(now, max_items=1) == ["FRESH"]

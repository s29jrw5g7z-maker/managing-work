import asyncio

from desk import scout


def _reset(tmp_path, monkeypatch):
    scout.PENDING.clear()
    scout.PENDING_SOURCE.clear()
    scout._dex_state.update(last=0.0, turn=0)
    scout._save_state.update(last=0.0)
    monkeypatch.setattr(scout, "_pending_path", lambda: str(tmp_path / "pending.json"))


def test_waiting_list_survives_a_restart(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    scout.add_pending("MintA", scout.NEW_POOL, 1000.0)
    scout.add_pending("MintB", scout.MIGRATION, 1100.0)
    scout.save_pending(now=2000.0, force=True)
    scout.PENDING.clear()
    scout.PENDING_SOURCE.clear()  # the restart
    assert scout.load_pending() == 2
    assert scout.PENDING["MintA"][0] == 1000.0
    assert scout.PENDING_SOURCE["MintA"] == scout.NEW_POOL
    assert scout.PENDING_SOURCE["MintB"] == scout.MIGRATION


def test_missing_or_broken_file_restores_nothing(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    assert scout.load_pending() == 0
    (tmp_path / "pending.json").write_text("{not json")
    assert scout.load_pending() == 0
    (tmp_path / "pending.json").write_text('{"MintX": "bad"}')
    assert scout.load_pending() == 0 and not scout.PENDING


def test_save_is_throttled(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    scout.add_pending("MintA", scout.NEW_POOL, 1000.0)
    scout.save_pending(now=5000.0)
    scout.add_pending("MintB", scout.NEW_POOL, 1000.0)
    scout.save_pending(now=5010.0)  # within 30s: not written
    scout.PENDING.clear()
    assert scout.load_pending() == 1


def test_dexscreener_mints_join_the_waiting_list_due_now(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)
    calls = []

    async def fake(path):
        calls.append(path)
        return ["DexMint1", "DexMint2"]

    monkeypatch.setattr(scout.dexscreener, "discovered_mints", fake)
    asyncio.run(scout.poll_dexscreener(now=10_000.0))
    asyncio.run(scout.poll_dexscreener(now=10_030.0))  # within a minute: no call
    asyncio.run(scout.poll_dexscreener(now=10_061.0))  # next list in turn
    assert calls == list(scout.dexscreener.DISCOVERY_PATHS[:2])
    assert scout.PENDING_SOURCE["DexMint1"] == scout.DEX
    assert scout._give_up_after("DexMint1") == scout.NEW_POOL_GIVE_UP_SECONDS
    assert "DexMint1" in scout.due_migrations(10_061.0)


def test_dexscreener_error_adds_nothing(tmp_path, monkeypatch):
    _reset(tmp_path, monkeypatch)

    async def boom(path):
        raise RuntimeError("429")

    monkeypatch.setattr(scout.dexscreener, "discovered_mints", boom)
    asyncio.run(scout.poll_dexscreener(now=10_000.0))
    assert not scout.PENDING

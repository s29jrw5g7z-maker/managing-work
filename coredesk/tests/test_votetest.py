"""Paper test of vote rules: rounds, outcomes and the per-rule comparison."""
import dataclasses
import sqlite3

from desk import votetest

AG = ["FEED", "RANK", "SURGE", "ALPHA", "COPY", "HOLD", "WHALE", "DEV"]


def _votes(mint, ts, yes=(), no=()):
    return [{"agent": a, "vote": "yes" if a in yes else ("no" if a in no else "abstain"), "mint": mint, "ts": ts + i}
            for i, a in enumerate(AG)]


def _cfg(monkeypatch, n=4):
    monkeypatch.setattr(votetest, "CONFIG", dataclasses.replace(votetest.CONFIG, min_agree=n))


def test_rounds_split_by_time():
    rs = votetest.rounds(_votes("A", 0, yes=AG[:4]) + _votes("A", 500, yes=AG[:2]))
    assert len(rs) == 2 and rs[0]["yes"] == 4 and rs[1]["yes"] == 2


def test_outcome_prefers_exit_then_shadow_and_gone_is_minus_100():
    rs = votetest.rounds(_votes("A", 0) + _votes("B", 0) + _votes("C", 0) + _votes("D", 0))
    done = votetest.attach_outcomes(rs, [{"mint": "B", "ts": 100, "change_pct": 30.0},
                                         {"mint": "C", "ts": 100, "change_pct": None},
                                         {"mint": "A", "ts": 100, "change_pct": 99.0}],
                                    [{"mint": "A", "ts": 3600, "pnl_pct": -18.0}])
    out = {d["mint"]: (d["outcome"], d["source"]) for d in done}
    assert out == {"A": (-18.0, "exit"), "B": (30.0, "shadow"), "C": (-100.0, "shadow")}   # D unknown: left out


def test_compare_rules(monkeypatch):
    _cfg(monkeypatch)
    done = [
        {**votetest.rounds(_votes("A", 0, yes=["FEED", "SURGE", "HOLD", "DEV"]))[0], "outcome": -40.0},   # now buys
        {**votetest.rounds(_votes("B", 0, yes=["ALPHA", "WHALE", "DEV"]))[0], "outcome": 80.0},           # heavier buys
        {**votetest.rounds(_votes("C", 0, yes=["ALPHA", "RANK", "HOLD", "DEV"], no=["SURGE"]))[0], "outcome": 60.0},  # a no
    ]
    res = {r["rule"]: r for r in votetest.compare(done)}
    now = res["nu: 0 nee, min. 4 ja"]
    assert now["buys"] == 1 and now["avg_pct"] == -40.0 and now["missed_50"] == 2
    heavy = res["ALPHA/WHALE/RANK tellen dubbel"]
    assert heavy["buys"] == 2 and heavy["avg_pct"] == 20.0 and heavy["missed_50"] == 1   # 0 nee stays required
    assert res["nu + ALPHA moet ja zeggen"]["buys"] == 0
    assert res["2 van ALPHA/WHALE/RANK ja, 0 nee"]["buys"] == 1


def test_from_db_and_log_line(monkeypatch, tmp_path):
    _cfg(monkeypatch)
    conn = sqlite3.connect(tmp_path / "t.db")
    conn.executescript("CREATE TABLE votes(agent, vote, mint, ts); CREATE TABLE shadow(mint, ts, change_pct, resolved_ts);"
                       "CREATE TABLE exits(mint, ts, pnl_pct);")
    import time
    t = time.time() - 3600
    conn.executemany("INSERT INTO votes VALUES(?,?,?,?)", [(v["agent"], v["vote"], v["mint"], v["ts"])
                                                           for v in _votes("A", t, yes=AG[:5])])
    conn.execute("INSERT INTO shadow VALUES('A', ?, 12.0, ?)", (t + 60, t + 7200))
    res = votetest.from_db(conn)
    assert res["rounds"] == 1 and res["rules"][0]["buys"] == 1
    line = votetest.log_line(res)
    assert line.startswith("VOTETEST 1 rondes") and "winnaars gemist" in line


def test_from_db_without_tables_is_empty(tmp_path):
    res = votetest.from_db(sqlite3.connect(tmp_path / "empty.db"))
    assert res["rounds"] == 0 and all(r["buys"] == 0 for r in res["rules"])

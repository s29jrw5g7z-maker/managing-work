from desk import learn


def test_scorecard_matches_votes_to_the_later_price():
    shadows = [{"mint": "A", "ts": 1000.0, "change_pct": 40.0},
               {"mint": "B", "ts": 2000.0, "change_pct": -50.0},
               {"mint": "C", "ts": 3000.0, "change_pct": None}]  # vanished
    votes = [{"agent": "SURGE", "vote": "yes", "mint": "A", "ts": 999.0},
             {"agent": "SURGE", "vote": "yes", "mint": "B", "ts": 1999.0},
             {"agent": "WHALE", "vote": "no", "mint": "B", "ts": 1999.0},
             {"agent": "WHALE", "vote": "no", "mint": "C", "ts": 2999.0},
             {"agent": "WHALE", "vote": "abstain", "mint": "A", "ts": 999.0},
             {"agent": "DEV", "vote": "yes", "mint": "A", "ts": 100.0}]  # too long before: not matched
    card = {a["agent"]: a for a in learn.scorecard(votes, shadows)}
    assert card["WHALE"]["right_pct"] == 100 and card["WHALE"]["no_n"] == 2 and card["WHALE"]["few"]
    assert card["SURGE"]["right_pct"] == 50 and card["SURGE"]["yes_avg"] == -5.0
    assert "DEV" not in card

"""What the agents learn from what happened: per agent, how the coins it said
yes or no to moved about two hours later (the shadow measurement).

Information only. Nothing here changes a vote, a filter or the core rule
(0 no and at least MIN_AGREE yes); the numbers are there so the user (and
Claude, with the user's go-ahead) can see which agent is worth listening to
before any threshold is touched."""
from __future__ import annotations

MATCH_SECONDS = 600  # a vote belongs to the shadow measurement taken right after it
MIN_SAMPLES = 5      # below this the dashboard says the number means little


def scorecard(votes: list[dict], shadows: list[dict]) -> list[dict]:
    """votes: {agent, vote, mint, ts}; shadows: resolved {mint, ts, change_pct}.
    Returns per agent: yes/no counts, average change after each, and how often
    the vote was right (yes then up, no then down or gone)."""
    by_mint: dict[str, list[dict]] = {}
    for s in shadows:
        by_mint.setdefault(s["mint"], []).append(s)
    stats: dict[str, dict] = {}
    for v in votes:
        if v["vote"] not in ("yes", "no"):
            continue
        match = next((s for s in by_mint.get(v["mint"], ())
                      if s["ts"] - MATCH_SECONDS <= v["ts"] <= s["ts"] + 5), None)
        if match is None:
            continue
        change = match["change_pct"]
        st = stats.setdefault(v["agent"], {"yes": [], "no": []})
        st[v["vote"]].append(change)
    out = []
    for agent, st in stats.items():
        def avg(xs):
            known = [x for x in xs if x is not None]
            return round(sum(known) / len(known), 1) if known else None
        right = sum(1 for c in st["yes"] if c is not None and c > 0) + \
            sum(1 for c in st["no"] if c is None or c < 0)
        n = len(st["yes"]) + len(st["no"])
        out.append({"agent": agent, "n": n, "yes_n": len(st["yes"]), "no_n": len(st["no"]),
                    "yes_avg": avg(st["yes"]), "no_avg": avg(st["no"]),
                    "right_pct": round(100 * right / n) if n else None, "few": n < MIN_SAMPLES})
    return sorted(out, key=lambda x: (-(x["right_pct"] or 0), -x["n"]))

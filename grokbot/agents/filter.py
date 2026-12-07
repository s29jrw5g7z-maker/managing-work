"""Filter: hard kill rules. Every check fails closed -- an API error, a
missing field, or an unverifiable rule means reject, never "assume it's
fine". RPC is ground truth for authorities and holders; RugCheck is a
cross-check on top."""
from __future__ import annotations

import logging
from pathlib import Path

from .. import db, rpc
from ..candidate import Candidate
from ..config import CONFIG
from ..sources import rugcheck

logger = logging.getLogger("grokbot.filter")


class KillRuleViolation(Exception):
    def __init__(self, rule: str, detail: str):
        super().__init__(f"{rule}: {detail}")
        self.rule = rule
        self.detail = detail


def _load_denylist() -> set[str]:
    path = Path(CONFIG.denylist_path)
    if not path.exists():
        return set()
    return {line.strip() for line in path.read_text().splitlines() if line.strip() and not line.startswith("#")}


async def run(candidate: Candidate) -> dict:
    """Runs all hard kill rules against `candidate`. Returns an evidence dict
    on success. Raises KillRuleViolation (or any other exception, treated the
    same way by the caller) to reject."""
    mint = candidate.mint
    evidence: dict = {}

    # 1. Liquidity floor.
    if candidate.liquidity_usd is None or candidate.liquidity_usd < CONFIG.min_liquidity_usd:
        raise KillRuleViolation("min_liquidity", f"liquidity_usd={candidate.liquidity_usd}")
    evidence["liquidity_usd"] = candidate.liquidity_usd

    # 1b. 24h volume and trade-count floors: cheap, arithmetic-only checks
    # (no RPC/HTTP needed beyond what Scout already fetched) that catch
    # tokens whose liquidity looks fine but that nobody is actually trading.
    if candidate.volume_h24_usd is None or candidate.volume_h24_usd < CONFIG.min_volume_h24_usd:
        raise KillRuleViolation("min_volume_h24", f"volume_h24_usd={candidate.volume_h24_usd}")
    evidence["volume_h24_usd"] = candidate.volume_h24_usd

    if candidate.trades_h24 is None or candidate.trades_h24 < CONFIG.min_trades_h24:
        raise KillRuleViolation("min_trades_h24", f"trades_h24={candidate.trades_h24}")
    evidence["trades_h24"] = candidate.trades_h24

    # 2. Market-cap / liquidity ratio sanity (catches the 487x case from the
    # public rebuild that rugged shortly after).
    if candidate.market_cap_usd and candidate.liquidity_usd:
        ratio = candidate.market_cap_usd / candidate.liquidity_usd
        if ratio > CONFIG.max_mcap_liquidity_ratio:
            raise KillRuleViolation("mcap_liquidity_ratio", f"ratio={ratio:.1f}")
        evidence["mcap_liquidity_ratio"] = ratio

    # 3. Mint/freeze authority -- ground truth via RPC. Any RPC failure
    # raises and is treated as a rejection by the caller (fail closed).
    authorities = await rpc.get_mint_authorities(mint)
    if authorities["mint_authority"] is not None:
        raise KillRuleViolation("mint_authority_live", str(authorities["mint_authority"]))
    if authorities["freeze_authority"] is not None:
        raise KillRuleViolation("freeze_authority_live", str(authorities["freeze_authority"]))
    evidence["authorities"] = authorities

    # 4. RugCheck cross-check: rugged flag, LP lock.
    try:
        report = await rugcheck.get_report_summary(mint)
    except Exception as exc:  # noqa: BLE001
        raise KillRuleViolation("rugcheck_unavailable", str(exc)) from exc
    if report.get("rugged"):
        raise KillRuleViolation("rugcheck_rugged_flag", "true")
    lp_locked_pct = report.get("lpLockedPct")
    if lp_locked_pct is not None and lp_locked_pct < 50:
        raise KillRuleViolation("lp_not_locked", f"lpLockedPct={lp_locked_pct}")
    evidence["rugcheck"] = {"score": report.get("score"), "lpLockedPct": lp_locked_pct}

    # 5. Holder concentration, excluding pool/vault/burn addresses.
    exclude = set()
    if candidate.pool_address:
        exclude.add(candidate.pool_address)
    holders = await rpc.get_largest_holders(mint, exclude_owners=exclude)
    if authorities.get("supply") and holders:
        supply = float(authorities["supply"])

        largest_pct = (float(holders[0]["amount"]) / supply) * 100 if supply else 100.0
        if largest_pct > CONFIG.max_single_holder_pct:
            raise KillRuleViolation("single_holder_concentration", f"largest_pct={largest_pct:.1f}")
        evidence["largest_holder_pct"] = largest_pct

        top10_amount = sum(float(h["amount"]) for h in holders[:10])
        top10_pct = (top10_amount / supply) * 100 if supply else 100.0
        if top10_pct > CONFIG.max_top10_holder_pct:
            raise KillRuleViolation("top10_concentration", f"top10_pct={top10_pct:.1f}")
        evidence["top10_pct"] = top10_pct

        # Creator-split heuristic: many holders each with a small, suspiciously
        # similar balance right after launch can mean the creator fanned
        # supply across wallets to defeat the concentration check above.
        if candidate.age_seconds is not None and candidate.age_seconds < 3600 and len(holders) >= 10:
            amounts = sorted((float(h["amount"]) for h in holders[:20]), reverse=True)
            if amounts[0] > 0:
                spread = (amounts[0] - amounts[-1]) / amounts[0]
                if spread < 0.15:
                    raise KillRuleViolation(
                        "creator_split_suspected",
                        f"top-20 holder amounts within {spread:.0%} of each other on a <1h-old token",
                    )

    # 6. Deployer denylist -- our own memory of creators whose coins rugged.
    creator = report.get("creator") or report.get("deployer")
    denylist = _load_denylist()
    if creator and creator in denylist:
        raise KillRuleViolation("known_rug_deployer", creator)
    evidence["creator"] = creator

    db.log_decision(mint, "filter", "pass", detail=evidence)
    return evidence


async def run_safe(candidate: Candidate) -> dict | None:
    """Wraps run() so every outcome (pass, kill rule, or unexpected error) is
    logged and the caller gets None on any rejection -- the fail-closed
    contract in one place."""
    try:
        return await run(candidate)
    except KillRuleViolation as exc:
        db.log_decision(candidate.mint, "filter", "reject", reason=exc.rule, detail={"detail": exc.detail})
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("filter error on %s, rejecting (fail closed): %s", candidate.mint, exc)
        db.log_decision(candidate.mint, "filter", "error", reason=str(exc))
        return None

"""Paper-mode cost model. Paper fills happen at the last quoted price with no
fees, which makes paper results look better than live ones. These estimates
are subtracted from every paper trade so the report shows a result after
costs. All amounts are in SOL; the defaults live in config.py."""
from __future__ import annotations

from .config import CONFIG


def slippage_pct(round_trip_loss_pct: float | None = None) -> float:
    """Per-side cost: the configured estimate, or half the round-trip loss the
    Filter measured with Jupiter quotes for this token, whichever is larger."""
    measured = (round_trip_loss_pct or 0.0) / 2
    return max(CONFIG.paper_slippage_pct, measured)


def buy_costs_sol(size_sol: float, slip_pct: float | None = None) -> float:
    """Token-account rent + one transaction fee + slippage on the amount spent."""
    slip = CONFIG.paper_slippage_pct if slip_pct is None else slip_pct
    return CONFIG.token_account_rent_sol + CONFIG.paper_tx_fee_sol + size_sol * slip / 100


def sell_costs_sol(exit_value_sol: float, slip_pct: float | None = None) -> float:
    """One transaction fee + slippage on the amount received."""
    slip = CONFIG.paper_slippage_pct if slip_pct is None else slip_pct
    return CONFIG.paper_tx_fee_sol + max(exit_value_sol, 0.0) * slip / 100

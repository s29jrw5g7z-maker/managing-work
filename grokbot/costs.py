"""Paper-mode cost model. Paper fills happen at the last quoted price with no
fees, which makes paper results look better than live ones. These estimates
are subtracted from every paper trade so the report shows a result after
costs. All amounts are in SOL; the defaults live in config.py."""
from __future__ import annotations

from .config import CONFIG


def buy_costs_sol(size_sol: float) -> float:
    """Token-account rent + one transaction fee + slippage on the amount spent."""
    return (CONFIG.token_account_rent_sol + CONFIG.paper_tx_fee_sol
            + size_sol * CONFIG.paper_slippage_pct / 100)


def sell_costs_sol(exit_value_sol: float) -> float:
    """One transaction fee + slippage on the amount received."""
    return CONFIG.paper_tx_fee_sol + max(exit_value_sol, 0.0) * CONFIG.paper_slippage_pct / 100

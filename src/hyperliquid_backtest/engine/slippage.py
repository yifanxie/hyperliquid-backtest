from __future__ import annotations

from decimal import Decimal

from hyperliquid_backtest.domain.common import bps_to_rate
from hyperliquid_backtest.domain.orders import Side


def apply_slippage(price: Decimal, side: Side, slippage_bps: Decimal) -> Decimal:
    rate = bps_to_rate(slippage_bps)
    if side == Side.BUY:
        return price * (Decimal("1") + rate)
    return price * (Decimal("1") - rate)

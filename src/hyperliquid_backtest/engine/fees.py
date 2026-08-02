from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hyperliquid_backtest.domain.common import bps_to_rate
from hyperliquid_backtest.domain.orders import Fill, LiquidityRole


@dataclass(frozen=True)
class StaticFeeModel:
    maker_fee_bps: Decimal
    taker_fee_bps: Decimal

    def cashflow_for(self, price: Decimal, quantity: Decimal, liquidity: LiquidityRole) -> Decimal:
        bps = self.maker_fee_bps if liquidity == LiquidityRole.MAKER else self.taker_fee_bps
        return -(price * quantity * bps_to_rate(bps))

    def for_fill(self, fill: Fill) -> Decimal:
        return self.cashflow_for(fill.price, fill.quantity, fill.liquidity)

from __future__ import annotations

from decimal import Decimal

from hyperliquid_backtest.domain.market_events import FundingRate
from hyperliquid_backtest.domain.portfolio import Position


class HourlyFundingModel:
    def cashflow(self, position: Position, event: FundingRate, fallback_price: Decimal) -> Decimal:
        if position.quantity == 0:
            return Decimal("0")
        oracle = event.oracle_price if event.oracle_price is not None else fallback_price
        return -(position.quantity * oracle * event.rate)

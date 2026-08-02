from __future__ import annotations

from decimal import Decimal

from hyperliquid_backtest.domain.orders import OrderIntent, Side, SizingSpec
from hyperliquid_backtest.domain.portfolio import close_side_for
from hyperliquid_backtest.strategies.protocol import BaseStrategy, StrategyContext


class BuyAndHoldStrategy(BaseStrategy):
    def __init__(
        self,
        side: str = "long",
        instrument_id: str | None = None,
        hold_bars: int | None = None,
    ) -> None:
        self.side = Side.from_direction(side)
        self.instrument_id = instrument_id
        self.hold_bars = hold_bars
        self._bars_seen = 0
        self._entered = False
        self._exit_sent = False

    def on_market_frame(self, context: StrategyContext, frame):
        instrument_id = self.instrument_id or next(iter(frame.candles))
        self._bars_seen += 1
        position = context.portfolio.positions.get(instrument_id)
        if not self._entered:
            self._entered = True
            return [
                OrderIntent(
                    instrument_id=instrument_id,
                    side=self.side,
                    sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                    reason="buy_and_hold_entry",
                )
            ]
        if (
            self.hold_bars is not None
            and position is not None
            and not position.is_flat
            and not self._exit_sent
            and self._bars_seen >= self.hold_bars
        ):
            self._exit_sent = True
            return [
                OrderIntent(
                    instrument_id=instrument_id,
                    side=close_side_for(position),
                    quantity=abs(position.quantity),
                    reduce_only=True,
                    reason="buy_and_hold_exit",
                )
            ]
        return []

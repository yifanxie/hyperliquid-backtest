from __future__ import annotations

from collections import deque
from decimal import Decimal

from hyperliquid_backtest.domain.orders import OrderIntent, Side, SizingSpec
from hyperliquid_backtest.domain.portfolio import close_side_for
from hyperliquid_backtest.strategies.protocol import BaseStrategy, StrategyContext


class MovingAverageCrossStrategy(BaseStrategy):
    def __init__(
        self,
        instrument_id: str | None = None,
        fast: int = 5,
        slow: int = 20,
        side: str = "long",
    ) -> None:
        if fast <= 0 or slow <= 0 or fast >= slow:
            raise ValueError("expected 0 < fast < slow")
        self.instrument_id = instrument_id
        self.fast = fast
        self.slow = slow
        self.side = Side.from_direction(side)
        self.prices: deque[Decimal] = deque(maxlen=slow)
        self.previous_signal = Decimal("0")

    def on_market_frame(self, context: StrategyContext, frame):
        instrument_id = self.instrument_id or next(iter(frame.candles))
        candle = frame.candles[instrument_id]
        self.prices.append(candle.close)
        if len(self.prices) < self.slow:
            return []
        prices = list(self.prices)
        fast_avg = sum(prices[-self.fast :]) / Decimal(self.fast)
        slow_avg = sum(prices) / Decimal(self.slow)
        signal = Decimal("1") if fast_avg > slow_avg else Decimal("-1")
        position = context.portfolio.positions.get(instrument_id)
        if signal == self.previous_signal:
            return []
        self.previous_signal = signal
        if signal > 0 and (position is None or position.is_flat):
            return [
                OrderIntent(
                    instrument_id=instrument_id,
                    side=self.side,
                    sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                    reason="ma_cross_entry",
                )
            ]
        if signal < 0 and position is not None and not position.is_flat:
            return [
                OrderIntent(
                    instrument_id=instrument_id,
                    side=close_side_for(position),
                    quantity=abs(position.quantity),
                    reduce_only=True,
                    reason="ma_cross_exit",
                )
            ]
        return []

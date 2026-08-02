from __future__ import annotations

from collections import deque
from decimal import Decimal
from statistics import mean, pstdev

from hyperliquid_backtest.domain.orders import OrderGroupIntent, PairLegIntent, Side, SizingSpec
from hyperliquid_backtest.domain.portfolio import close_side_for
from hyperliquid_backtest.strategies.protocol import BaseStrategy, StrategyContext


class PairZScoreStrategy(BaseStrategy):
    def __init__(
        self,
        first: str,
        second: str,
        beta: str | Decimal = Decimal("1"),
        window: int = 30,
        entry_z: str | Decimal = Decimal("2"),
        exit_z: str | Decimal = Decimal("0.5"),
    ) -> None:
        if first == second:
            raise ValueError("pair instruments must differ")
        if window < 2:
            raise ValueError("window must be at least 2")
        self.first = first
        self.second = second
        self.beta = Decimal(str(beta))
        self.window = window
        self.entry_z = Decimal(str(entry_z))
        self.exit_z = Decimal(str(exit_z))
        self.spreads: deque[Decimal] = deque(maxlen=window)
        self.position_state = "flat"

    def on_market_frame(self, context: StrategyContext, frame):
        if self.first not in frame.candles or self.second not in frame.candles:
            return []
        first_price = frame.candles[self.first].close
        second_price = frame.candles[self.second].close
        spread = first_price - self.beta * second_price
        self.spreads.append(spread)
        if len(self.spreads) < self.window:
            return []
        avg = Decimal(str(mean(self.spreads)))
        std = Decimal(str(pstdev(self.spreads)))
        if std == 0:
            return []
        zscore = (spread - avg) / std

        first_position = context.portfolio.positions.get(self.first)
        second_position = context.portfolio.positions.get(self.second)
        have_pair = (
            first_position is not None
            and second_position is not None
            and not first_position.is_flat
            and not second_position.is_flat
        )

        if have_pair and abs(zscore) <= self.exit_z:
            return [
                OrderGroupIntent(
                    legs=[
                        PairLegIntent(
                            instrument_id=self.first,
                            side=close_side_for(first_position),
                            quantity=abs(first_position.quantity),
                        ),
                        PairLegIntent(
                            instrument_id=self.second,
                            side=close_side_for(second_position),
                            quantity=abs(second_position.quantity),
                        ),
                    ],
                    reason="pair_zscore_exit",
                )
            ]
        if have_pair:
            return []
        if zscore >= self.entry_z:
            return [
                OrderGroupIntent(
                    legs=[
                        PairLegIntent(
                            instrument_id=self.first,
                            side=Side.SELL,
                            sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                            hedge_ratio=Decimal("1"),
                        ),
                        PairLegIntent(
                            instrument_id=self.second,
                            side=Side.BUY,
                            sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                            hedge_ratio=self.beta,
                        ),
                    ],
                    reason="pair_zscore_short_spread",
                )
            ]
        if zscore <= -self.entry_z:
            return [
                OrderGroupIntent(
                    legs=[
                        PairLegIntent(
                            instrument_id=self.first,
                            side=Side.BUY,
                            sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                            hedge_ratio=Decimal("1"),
                        ),
                        PairLegIntent(
                            instrument_id=self.second,
                            side=Side.SELL,
                            sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                            hedge_ratio=self.beta,
                        ),
                    ],
                    reason="pair_zscore_long_spread",
                )
            ]
        return []

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from hyperliquid_backtest.domain.market_events import MarketFrame
from hyperliquid_backtest.domain.orders import Fill, OrderGroupIntent, OrderIntent
from hyperliquid_backtest.domain.portfolio import Portfolio


@dataclass
class StrategyContext:
    portfolio: Portfolio
    marks: dict[str, object]
    metadata: dict[str, object] = field(default_factory=dict)
    state: dict[str, object] = field(default_factory=dict)


class Strategy(Protocol):
    def on_start(self, context: StrategyContext) -> None:
        """Initialize strategy state without future market access."""

    def on_market_frame(
        self,
        context: StrategyContext,
        frame: MarketFrame,
    ) -> list[OrderIntent | OrderGroupIntent]:
        """Return order intents from the currently visible synchronized frame."""

    def on_order_event(
        self,
        context: StrategyContext,
        event: Fill,
    ) -> list[OrderIntent | OrderGroupIntent]:
        """React to accepted, rejected, partial, filled, or canceled orders."""

    def on_finish(self, context: StrategyContext) -> None:
        """Finalize strategy state."""


class BaseStrategy:
    def on_start(self, context: StrategyContext) -> None:
        return None

    def on_order_event(
        self,
        context: StrategyContext,
        event: Fill,
    ) -> list[OrderIntent | OrderGroupIntent]:
        return []

    def on_finish(self, context: StrategyContext) -> None:
        return None

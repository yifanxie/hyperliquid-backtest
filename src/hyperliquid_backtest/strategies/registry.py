from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hyperliquid_backtest.domain.errors import StrategyError
from hyperliquid_backtest.strategies.examples.buy_and_hold import BuyAndHoldStrategy
from hyperliquid_backtest.strategies.examples.moving_average_cross import MovingAverageCrossStrategy
from hyperliquid_backtest.strategies.examples.pair_zscore import PairZScoreStrategy
from hyperliquid_backtest.strategies.protocol import Strategy


StrategyFactory = Callable[..., Strategy]


class StrategyRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, StrategyFactory] = {}

    def register(self, name: str, factory: StrategyFactory) -> None:
        self._factories[name] = factory

    def create(self, name: str, params: dict[str, Any] | None = None) -> Strategy:
        if name not in self._factories:
            raise StrategyError(f"unknown strategy '{name}'. Available: {', '.join(self.names())}")
        return self._factories[name](**(params or {}))

    def names(self) -> list[str]:
        return sorted(self._factories)


def default_registry() -> StrategyRegistry:
    registry = StrategyRegistry()
    registry.register("buy_and_hold", BuyAndHoldStrategy)
    registry.register("moving_average_cross", MovingAverageCrossStrategy)
    registry.register("pair_zscore", PairZScoreStrategy)
    return registry

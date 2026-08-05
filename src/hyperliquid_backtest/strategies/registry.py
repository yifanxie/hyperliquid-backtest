from __future__ import annotations

from collections.abc import Callable
from typing import Any

from hyperliquid_backtest.domain.errors import StrategyError
from hyperliquid_backtest.strategies.descriptors import (
    BuyAndHoldParams,
    MovingAverageCrossParams,
    NumeraiCryptoWeeklyTopParams,
    PairZScoreParams,
    StrategyDefinition,
    strategy_definition,
)
from hyperliquid_backtest.strategies.examples.buy_and_hold import BuyAndHoldStrategy
from hyperliquid_backtest.strategies.examples.moving_average_cross import MovingAverageCrossStrategy
from hyperliquid_backtest.strategies.examples.pair_zscore import PairZScoreStrategy
from hyperliquid_backtest.strategies.numerai_crypto_weekly_top import NumeraiCryptoWeeklyTopStrategy
from hyperliquid_backtest.strategies.protocol import Strategy

StrategyFactory = Callable[..., Strategy]


class StrategyRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, StrategyFactory] = {}
        self._definitions: dict[str, StrategyDefinition] = {}

    def register(
        self,
        name: str,
        factory: StrategyFactory,
        definition: StrategyDefinition | None = None,
    ) -> None:
        self._factories[name] = factory
        if definition is not None:
            self._definitions[name] = definition

    def create(self, name: str, params: dict[str, Any] | None = None) -> Strategy:
        if name not in self._factories:
            raise StrategyError(f"unknown strategy '{name}'. Available: {', '.join(self.names())}")
        return self._factories[name](**(params or {}))

    def names(self) -> list[str]:
        return sorted(self._factories)

    def definitions(self, *, ui_only: bool = False) -> list[StrategyDefinition]:
        definitions = sorted(self._definitions.values(), key=lambda item: item.name)
        if ui_only:
            return [definition for definition in definitions if definition.ui_supported]
        return definitions

    def definition(self, name: str) -> StrategyDefinition | None:
        return self._definitions.get(name)


def default_registry() -> StrategyRegistry:
    registry = StrategyRegistry()
    registry.register(
        "buy_and_hold",
        BuyAndHoldStrategy,
        strategy_definition(
            name="buy_and_hold",
            display_name="Buy and Hold",
            description="Open one long or short position and optionally close after fixed bars.",
            documentation="Useful as a baseline for a single instrument.",
            factory=BuyAndHoldStrategy,
            parameter_model=BuyAndHoldParams,
        ),
    )
    registry.register(
        "moving_average_cross",
        MovingAverageCrossStrategy,
        strategy_definition(
            name="moving_average_cross",
            display_name="Moving Average Cross",
            description="Enter on a fast/slow moving-average cross and exit on reversal.",
            documentation="Uses close prices and one configured entry direction.",
            factory=MovingAverageCrossStrategy,
            parameter_model=MovingAverageCrossParams,
        ),
    )
    registry.register(
        "pair_zscore",
        PairZScoreStrategy,
        strategy_definition(
            name="pair_zscore",
            display_name="Pair Z-Score",
            description="Trade two instruments when spread z-score reaches a threshold.",
            documentation="Supports two-leg pair entries and exits.",
            factory=PairZScoreStrategy,
            parameter_model=PairZScoreParams,
        ),
    )
    registry.register(
        "numerai_crypto_weekly_top",
        NumeraiCryptoWeeklyTopStrategy,
        strategy_definition(
            name="numerai_crypto_weekly_top",
            display_name="Numerai Crypto Weekly Top",
            description="Trade the top available Numerai Crypto token each week.",
            documentation="Requires a local Numerai signal CSV and daily Hyperliquid candles.",
            factory=NumeraiCryptoWeeklyTopStrategy,
            parameter_model=NumeraiCryptoWeeklyTopParams,
        ),
    )
    return registry

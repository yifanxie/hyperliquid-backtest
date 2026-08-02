from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from hyperliquid_backtest.application.backtests import BacktestService
from hyperliquid_backtest.application.live_market import LiveMarketService
from hyperliquid_backtest.application.market_data import MarketDataService
from hyperliquid_backtest.application.results import ResultService


@dataclass(frozen=True)
class Toolkit:
    runtime_root: Path
    backtests: BacktestService
    market_data: MarketDataService
    live_market: LiveMarketService
    results: ResultService

    @classmethod
    def open_local(cls, runtime_root: str | Path = "var") -> "Toolkit":
        root = Path(runtime_root)
        root.mkdir(parents=True, exist_ok=True)
        market_data = MarketDataService(root)
        return cls(
            runtime_root=root,
            backtests=BacktestService(root, market_data=market_data),
            market_data=market_data,
            live_market=LiveMarketService(),
            results=ResultService(root),
        )

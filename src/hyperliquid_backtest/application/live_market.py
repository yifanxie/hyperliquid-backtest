from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

from hyperliquid_backtest.adapters.hyperliquid.websocket import HyperliquidWebSocketClient
from hyperliquid_backtest.data.ports import MarketSubscription
from hyperliquid_backtest.domain.market_events import MarketContext


class LiveMarketService:
    def __init__(self, network: str = "mainnet") -> None:
        self.client = HyperliquidWebSocketClient(network)

    async def subscribe(
        self, subscriptions: Sequence[MarketSubscription]
    ) -> AsyncIterator[MarketContext]:
        async for event in self.client.subscribe(subscriptions):
            yield event

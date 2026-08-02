from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import websockets

from hyperliquid_backtest.adapters.hyperliquid.identifiers import coin_from_instrument_id
from hyperliquid_backtest.data.ports import MarketSubscription
from hyperliquid_backtest.domain.market_events import MarketContext


WS_URLS = {
    "mainnet": "wss://api.hyperliquid.xyz/ws",
    "testnet": "wss://api.hyperliquid-testnet.xyz/ws",
}


class HyperliquidWebSocketClient:
    def __init__(self, network: str = "mainnet", reconnect_delay: float = 2.0) -> None:
        self.network = network
        self.url = WS_URLS[network]
        self.reconnect_delay = reconnect_delay

    async def subscribe(
        self, subscriptions: Sequence[MarketSubscription]
    ) -> AsyncIterator[MarketContext]:
        while True:
            try:
                async with websockets.connect(self.url) as ws:
                    for subscription in subscriptions:
                        await ws.send(json.dumps({"method": "subscribe", "subscription": self._payload(subscription)}))
                    async for message in ws:
                        parsed = json.loads(message)
                        context = self._parse_context(parsed)
                        if context is not None:
                            yield context
            except Exception:
                await asyncio.sleep(self.reconnect_delay)

    def _payload(self, subscription: MarketSubscription) -> dict[str, Any]:
        coin = coin_from_instrument_id(subscription.instrument_id)
        if subscription.channel == "l2Book":
            return {"type": "l2Book", "coin": coin}
        if subscription.channel == "candle":
            return {"type": "candle", "coin": coin, "interval": subscription.interval or "1m"}
        return {"type": subscription.channel, "coin": coin}

    def _parse_context(self, payload: dict[str, Any]) -> MarketContext | None:
        channel = payload.get("channel")
        data = payload.get("data")
        now_ms = int(datetime.now(tz=UTC).timestamp() * 1000)
        if channel == "activeAssetCtx" and isinstance(data, dict):
            coin = data.get("coin")
            ctx = data.get("ctx", data)
            if coin:
                return MarketContext(
                    instrument_id=f"hyperliquid:{self.network}:perp:default:{coin}",
                    timestamp=int(ctx.get("time", now_ms)),
                    mark=Decimal(str(ctx["markPx"])) if ctx.get("markPx") is not None else None,
                    oracle=Decimal(str(ctx["oraclePx"])) if ctx.get("oraclePx") is not None else None,
                    mid=Decimal(str(ctx["midPx"])) if ctx.get("midPx") is not None else None,
                    funding=Decimal(str(ctx["funding"])) if ctx.get("funding") is not None else None,
                    open_interest=Decimal(str(ctx["openInterest"])) if ctx.get("openInterest") else None,
                    source="hyperliquid_ws:activeAssetCtx",
                )
        return None

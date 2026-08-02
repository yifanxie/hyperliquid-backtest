from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx

from hyperliquid_backtest.adapters.hyperliquid.identifiers import coin_from_instrument_id, perp_instrument_id
from hyperliquid_backtest.adapters.hyperliquid.rate_limit import AsyncTokenBucket
from hyperliquid_backtest.domain.common import utc_ms
from hyperliquid_backtest.domain.instruments import Instrument
from hyperliquid_backtest.domain.market_events import BarInterval, Candle, FundingRate


INFO_URLS = {
    "mainnet": "https://api.hyperliquid.xyz/info",
    "testnet": "https://api.hyperliquid-testnet.xyz/info",
}


class HyperliquidInfoClient:
    def __init__(self, network: str = "mainnet", timeout: float = 20.0) -> None:
        self.network = network
        self.url = INFO_URLS[network]
        self.timeout = timeout
        self.bucket = AsyncTokenBucket(capacity=1200, refill_per_second=20)

    async def post_info(self, payload: dict[str, Any], weight: float = 20) -> Any:
        await self.bucket.acquire(weight)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(self.url, json=payload)
            response.raise_for_status()
            return response.json()

    async def instruments(self) -> list[Instrument]:
        payload = await self.post_info({"type": "meta"})
        universe = payload.get("universe", [])
        instruments: list[Instrument] = []
        for index, item in enumerate(universe):
            coin = str(item["name"])
            instruments.append(
                Instrument(
                    instrument_id=perp_instrument_id(coin),
                    native_market_id=coin,
                    coin=coin,
                    action_asset_id=index,
                    display_symbol=coin,
                    base_asset=coin,
                    size_decimals=int(item.get("szDecimals", 5)),
                    max_leverage=int(item.get("maxLeverage", 1)),
                    only_isolated=bool(item.get("onlyIsolated", False)),
                    active=not bool(item.get("isDelisted", False)),
                    metadata_hash=None,
                )
            )
        return instruments

    async def fetch_candles(
        self,
        instrument_id: str,
        interval: BarInterval,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[Candle]:
        coin = coin_from_instrument_id(instrument_id)
        raw = await self.post_info(
            {
                "type": "candleSnapshot",
                "req": {
                    "coin": coin,
                    "interval": interval.value,
                    "startTime": utc_ms(start),
                    "endTime": utc_ms(end),
                },
            },
            weight=20,
        )
        for row in sorted(raw, key=lambda item: int(item["t"])):
            yield Candle(
                instrument_id=instrument_id,
                interval=interval,
                open_time=int(row["t"]),
                close_time=int(row["T"]),
                open=row["o"],
                high=row["h"],
                low=row["l"],
                close=row["c"],
                volume=row.get("v", "0"),
                trade_count=int(row["n"]) if "n" in row else None,
                source="hyperliquid_info:candleSnapshot",
            )

    async def fetch_funding(
        self,
        instrument_id: str,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[FundingRate]:
        coin = coin_from_instrument_id(instrument_id)
        raw = await self.post_info(
            {
                "type": "fundingHistory",
                "coin": coin,
                "startTime": utc_ms(start),
                "endTime": utc_ms(end),
            },
            weight=20,
        )
        for row in sorted(raw, key=lambda item: int(item["time"])):
            yield FundingRate(
                instrument_id=instrument_id,
                timestamp=int(row["time"]),
                rate=Decimal(str(row.get("fundingRate", "0"))),
                oracle_price=None,
                premium=row.get("premium"),
                source="hyperliquid_info:fundingHistory",
            )

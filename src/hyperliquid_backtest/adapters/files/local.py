from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

from hyperliquid_backtest.data.normalize import (
    load_candles_csv,
    load_candles_jsonl,
    load_funding_csv,
    load_funding_jsonl,
)
from hyperliquid_backtest.domain.common import utc_ms
from hyperliquid_backtest.domain.market_events import BarInterval, Candle, FundingRate


class LocalFileMarketData:
    def __init__(
        self,
        candles_path: Path,
        funding_path: Path | None = None,
        *,
        file_format: str = "csv",
    ) -> None:
        self.candles_path = candles_path
        self.funding_path = funding_path
        self.file_format = file_format

    async def fetch_candles(
        self,
        instrument_id: str,
        interval: BarInterval,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[Candle]:
        loader = load_candles_jsonl if self.file_format == "jsonl" else load_candles_csv
        start_ms = utc_ms(start)
        end_ms = utc_ms(end)
        candles = loader(self.candles_path, interval)
        for candle in sorted(candles, key=lambda item: item.open_time):
            if (
                candle.instrument_id == instrument_id
                and candle.interval == interval
                and start_ms <= candle.open_time < end_ms
            ):
                yield candle

    async def fetch_funding(
        self,
        instrument_id: str,
        start: datetime,
        end: datetime,
    ) -> AsyncIterator[FundingRate]:
        if self.funding_path is None:
            return
        loader = load_funding_jsonl if self.file_format == "jsonl" else load_funding_csv
        start_ms = utc_ms(start)
        end_ms = utc_ms(end)
        rates = loader(self.funding_path)
        for rate in sorted(rates, key=lambda item: item.timestamp):
            if rate.instrument_id == instrument_id and start_ms <= rate.timestamp < end_ms:
                yield rate

from __future__ import annotations

from pathlib import Path

from hyperliquid_backtest.adapters.files.local import LocalFileMarketData
from hyperliquid_backtest.adapters.hyperliquid.rest import HyperliquidInfoClient
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.normalize import synthetic_candles
from hyperliquid_backtest.data.numerai_crypto import resolve_numerai_universe
from hyperliquid_backtest.domain.market_events import Candle, FundingRate


class MarketDataService:
    def __init__(self, runtime_root: Path) -> None:
        self.runtime_root = runtime_root

    async def load_for_backtest(self, config: BacktestConfig) -> tuple[list[Candle], list[FundingRate]]:
        if config.data.mode == "synthetic":
            synthetic = config.data.synthetic
            assert synthetic is not None
            candles = synthetic_candles(
                config.data.instruments,
                config.data.interval,
                config.data.start,
                synthetic.bars,
                synthetic.start_price,
                synthetic.step,
            )
            return candles, []

        if config.data.mode in {"csv", "jsonl"}:
            assert config.data.candles_path is not None
            source = LocalFileMarketData(
                config.data.candles_path,
                config.data.funding_path,
                file_format=config.data.mode,
            )
            candles: list[Candle] = []
            rates: list[FundingRate] = []
            for instrument_id in config.data.instruments:
                async for candle in source.fetch_candles(
                    instrument_id,
                    config.data.interval,
                    config.data.start,
                    config.data.end,
                ):
                    candles.append(candle)
                async for rate in source.fetch_funding(instrument_id, config.data.start, config.data.end):
                    rates.append(rate)
            return sorted(candles, key=lambda item: (item.open_time, item.instrument_id)), sorted(
                rates,
                key=lambda item: (item.timestamp, item.instrument_id),
            )

        client = HyperliquidInfoClient()
        if config.strategy.name == "numerai_crypto_weekly_top":
            resolution = await resolve_numerai_universe(config, client)
            candles = [
                candle
                for instrument_candles in resolution.candles_by_instrument.values()
                for candle in instrument_candles
            ]
            rates: list[FundingRate] = []
            if config.costs.funding:
                for instrument_id in config.data.instruments:
                    async for rate in client.fetch_funding(
                        instrument_id,
                        config.data.start,
                        config.data.end,
                    ):
                        rates.append(rate)
            return sorted(candles, key=lambda item: (item.open_time, item.instrument_id)), sorted(
                rates,
                key=lambda item: (item.timestamp, item.instrument_id),
            )

        candles = []
        rates = []
        for instrument_id in config.data.instruments:
            async for candle in client.fetch_candles(
                instrument_id,
                config.data.interval,
                config.data.start,
                config.data.end,
            ):
                candles.append(candle)
            async for rate in client.fetch_funding(instrument_id, config.data.start, config.data.end):
                rates.append(rate)
        return sorted(candles, key=lambda item: (item.open_time, item.instrument_id)), sorted(
            rates,
            key=lambda item: (item.timestamp, item.instrument_id),
        )

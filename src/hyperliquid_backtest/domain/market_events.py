from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator, model_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal, require_positive


class BarInterval(StrEnum):
    M1 = "1m"
    M3 = "3m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


INTERVAL_MS = {
    BarInterval.M1: 60_000,
    BarInterval.M3: 180_000,
    BarInterval.M5: 300_000,
    BarInterval.M15: 900_000,
    BarInterval.H1: 3_600_000,
    BarInterval.H4: 14_400_000,
    BarInterval.D1: 86_400_000,
}


class Candle(StrictBaseModel):
    instrument_id: str
    interval: BarInterval = BarInterval.M1
    open_time: int = Field(ge=0)
    close_time: int = Field(ge=0)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal = Decimal("0")
    trade_count: int | None = None
    source: str = "unknown"

    @field_validator("open", "high", "low", "close", "volume", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

    @model_validator(mode="after")
    def _validate_ohlc(self) -> "Candle":
        for field_name in ("open", "high", "low", "close"):
            require_positive(getattr(self, field_name), field_name)
        if self.close_time <= self.open_time:
            raise ValueError("close_time must be after open_time")
        if self.low > self.high:
            raise ValueError("low cannot exceed high")
        if not (self.low <= self.open <= self.high):
            raise ValueError("open must be inside [low, high]")
        if not (self.low <= self.close <= self.high):
            raise ValueError("close must be inside [low, high]")
        if self.volume < 0:
            raise ValueError("volume cannot be negative")
        return self


class FundingRate(StrictBaseModel):
    instrument_id: str
    timestamp: int = Field(ge=0)
    rate: Decimal
    oracle_price: Decimal | None = None
    premium: Decimal | None = None
    source: str = "unknown"

    @field_validator("rate", "oracle_price", "premium", mode="before")
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)


class MarketContext(StrictBaseModel):
    instrument_id: str
    timestamp: int = Field(ge=0)
    mark: Decimal | None = None
    oracle: Decimal | None = None
    mid: Decimal | None = None
    funding: Decimal | None = None
    open_interest: Decimal | None = None
    source: str = "unknown"

    @field_validator("mark", "oracle", "mid", "funding", "open_interest", mode="before")
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)


class MarketFrame(StrictBaseModel):
    timestamp: int
    candles: dict[str, Candle] = Field(default_factory=dict)
    contexts: dict[str, MarketContext] = Field(default_factory=dict)
    funding: dict[str, FundingRate] = Field(default_factory=dict)

    def candle(self, instrument_id: str) -> Candle:
        return self.candles[instrument_id]

    def price_for(self, instrument_id: str) -> Decimal:
        context = self.contexts.get(instrument_id)
        if context and context.mark is not None:
            return context.mark
        return self.candles[instrument_id].close

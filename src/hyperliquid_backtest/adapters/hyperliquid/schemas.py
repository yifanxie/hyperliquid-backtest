from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal


class HyperliquidMetaAsset(StrictBaseModel):
    name: str
    szDecimals: int = Field(ge=0, le=8)
    maxLeverage: int = Field(default=1, ge=1)
    onlyIsolated: bool = False
    isDelisted: bool = False


class HyperliquidCandleRow(StrictBaseModel):
    t: int
    T: int
    s: str
    i: str
    o: Decimal
    c: Decimal
    h: Decimal
    l: Decimal
    v: Decimal
    n: int | None = None

    @field_validator("o", "c", "h", "l", "v", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)


class HyperliquidFundingRow(StrictBaseModel):
    coin: str
    fundingRate: Decimal
    premium: Decimal | None = None
    time: int

    @field_validator("fundingRate", "premium", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)

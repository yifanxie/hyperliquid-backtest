from __future__ import annotations

import hashlib
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from hyperliquid_backtest.domain.common import (
    StrictBaseModel,
    parse_decimal,
    quantize_down,
    require_positive,
)


class Network(StrEnum):
    MAINNET = "mainnet"
    TESTNET = "testnet"


class MarketKind(StrEnum):
    PERP = "perp"
    SPOT = "spot"


class MarginMode(StrEnum):
    CROSS = "cross"
    ISOLATED = "isolated"


class AccountMode(StrEnum):
    STANDARD = "standard"
    UNIFIED = "unified"
    PORTFOLIO = "portfolio"


class Instrument(StrictBaseModel):
    instrument_id: str
    venue: str = "hyperliquid"
    network: Network = Network.MAINNET
    market_kind: MarketKind = MarketKind.PERP
    dex: str = "default"
    native_market_id: str
    coin: str
    action_asset_id: int | None = None
    display_symbol: str
    base_asset: str
    quote_asset: str = "USDC"
    collateral_asset: str = "USDC"
    size_decimals: int = Field(ge=0, le=8)
    max_leverage: int = Field(default=1, ge=1)
    min_notional: Decimal = Decimal("10")
    only_isolated: bool = False
    active: bool = True
    metadata_hash: str | None = None

    @field_validator("min_notional", mode="before")
    @classmethod
    def _parse_min_notional(cls, value: Any) -> Decimal:
        return require_positive(parse_decimal(value, "min_notional"), "min_notional")

    @classmethod
    def from_symbol(
        cls,
        symbol: str,
        *,
        network: Network = Network.MAINNET,
        market_kind: MarketKind = MarketKind.PERP,
        dex: str = "default",
        size_decimals: int = 5,
        max_leverage: int = 50,
    ) -> "Instrument":
        instrument_id = make_instrument_id(network, market_kind, dex, symbol)
        metadata_hash = hashlib.sha256(
            f"{instrument_id}:{size_decimals}:{max_leverage}".encode()
        ).hexdigest()
        return cls(
            instrument_id=instrument_id,
            network=network,
            market_kind=market_kind,
            dex=dex,
            native_market_id=symbol,
            coin=symbol,
            display_symbol=symbol,
            base_asset=symbol,
            size_decimals=size_decimals,
            max_leverage=max_leverage,
            metadata_hash=metadata_hash,
        )

    @property
    def max_price_decimals(self) -> int:
        max_decimals = 6 if self.market_kind == MarketKind.PERP else 8
        return max(0, max_decimals - self.size_decimals)

    def quantize_size(self, size: Decimal) -> Decimal:
        return quantize_down(size, self.size_decimals)

    def quantize_price(self, price: Decimal) -> Decimal:
        return quantize_down(price, self.max_price_decimals)

    def validate_order(
        self,
        price: Decimal,
        size: Decimal,
        leverage: int,
        margin_mode: MarginMode | None = None,
    ) -> list[str]:
        errors: list[str] = []
        if leverage < 1 or leverage > self.max_leverage:
            errors.append(f"leverage {leverage} exceeds captured max {self.max_leverage}")
        if abs(size) != self.quantize_size(abs(size)):
            errors.append(f"size exceeds {self.size_decimals} decimal places")
        if price != self.quantize_price(price):
            errors.append(f"price exceeds {self.max_price_decimals} decimal places")
        if abs(size) * price < self.min_notional:
            errors.append(f"notional below minimum {self.min_notional}")
        if self.only_isolated and margin_mode != MarginMode.ISOLATED:
            errors.append("instrument is isolated-only; cross orders are invalid")
        return errors


def make_instrument_id(
    network: Network | str,
    market_kind: MarketKind | str,
    dex: str,
    native_market_id: str,
    venue: str = "hyperliquid",
) -> str:
    return f"{venue}:{str(network)}:{str(market_kind)}:{dex}:{native_market_id}"


def parse_instrument_id(instrument_id: str) -> dict[str, str]:
    parts = instrument_id.split(":")
    if len(parts) != 5:
        raise ValueError(
            "instrument_id must be {venue}:{network}:{market_kind}:{dex}:{native_market_id}"
        )
    venue, network, market_kind, dex, native_market_id = parts
    return {
        "venue": venue,
        "network": network,
        "market_kind": market_kind,
        "dex": dex,
        "native_market_id": native_market_id,
    }

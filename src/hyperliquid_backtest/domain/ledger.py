from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import Field, field_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal


class LedgerEntryType(StrEnum):
    CASH = "cash"
    FEE = "fee"
    FUNDING = "funding"
    REALIZED_PNL = "realized_pnl"
    UNREALIZED_PNL = "unrealized_pnl"
    MARGIN = "margin"
    LIQUIDATION = "liquidation"
    ADJUSTMENT = "adjustment"


class LedgerEntry(StrictBaseModel):
    entry_id: str = Field(default_factory=lambda: f"led_{uuid4().hex}")
    timestamp: int
    entry_type: LedgerEntryType
    amount: Decimal
    balance_after: Decimal
    instrument_id: str | None = None
    order_id: str | None = None
    fill_id: str | None = None
    reason: str = ""

    @field_validator("amount", "balance_after", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

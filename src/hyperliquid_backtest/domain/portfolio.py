from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from hyperliquid_backtest.domain.common import DECIMAL_ZERO, StrictBaseModel, parse_decimal
from hyperliquid_backtest.domain.instruments import MarginMode
from hyperliquid_backtest.domain.orders import Fill, Side


class Position(StrictBaseModel):
    instrument_id: str
    quantity: Decimal = Decimal("0")
    average_entry_price: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    leverage: int = Field(default=1, ge=1)
    margin_mode: MarginMode = MarginMode.CROSS

    @field_validator("quantity", "average_entry_price", "realized_pnl", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

    @property
    def is_flat(self) -> bool:
        return self.quantity == DECIMAL_ZERO

    def unrealized_pnl(self, mark_price: Decimal) -> Decimal:
        if self.is_flat:
            return DECIMAL_ZERO
        return self.quantity * (mark_price - self.average_entry_price)

    def notional(self, mark_price: Decimal) -> Decimal:
        return abs(self.quantity) * mark_price

    def apply_fill(self, fill: Fill) -> Decimal:
        signed_qty = fill.quantity * fill.side.signed_multiplier
        if self.quantity == DECIMAL_ZERO or same_sign(self.quantity, signed_qty):
            new_qty = self.quantity + signed_qty
            total_cost = self.average_entry_price * abs(self.quantity) + fill.price * abs(signed_qty)
            self.quantity = new_qty
            self.average_entry_price = total_cost / abs(new_qty) if new_qty else DECIMAL_ZERO
            return DECIMAL_ZERO

        closing_qty = min(abs(self.quantity), abs(signed_qty))
        if self.quantity > 0:
            realized = closing_qty * (fill.price - self.average_entry_price)
        else:
            realized = closing_qty * (self.average_entry_price - fill.price)
        self.realized_pnl += realized

        new_qty = self.quantity + signed_qty
        if new_qty == DECIMAL_ZERO:
            self.quantity = DECIMAL_ZERO
            self.average_entry_price = DECIMAL_ZERO
        elif not same_sign(self.quantity, new_qty):
            self.quantity = new_qty
            self.average_entry_price = fill.price
        else:
            self.quantity = new_qty
        return realized


class Portfolio(StrictBaseModel):
    initial_balance: Decimal
    cash: Decimal
    positions: dict[str, Position] = Field(default_factory=dict)

    @field_validator("initial_balance", "cash", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

    @classmethod
    def with_balance(cls, initial_balance: Decimal) -> "Portfolio":
        return cls(initial_balance=initial_balance, cash=initial_balance)

    def position(self, instrument_id: str, leverage: int = 1, margin_mode: MarginMode = MarginMode.CROSS) -> Position:
        if instrument_id not in self.positions:
            self.positions[instrument_id] = Position(
                instrument_id=instrument_id,
                leverage=leverage,
                margin_mode=margin_mode,
            )
        return self.positions[instrument_id]

    def apply_cashflow(self, amount: Decimal) -> Decimal:
        self.cash += amount
        return self.cash

    def equity(self, marks: dict[str, Decimal]) -> Decimal:
        return self.cash + sum(
            position.unrealized_pnl(marks[instrument_id])
            for instrument_id, position in self.positions.items()
            if instrument_id in marks
        )

    def gross_notional(self, marks: dict[str, Decimal]) -> Decimal:
        return sum(
            position.notional(marks[instrument_id])
            for instrument_id, position in self.positions.items()
            if instrument_id in marks
        )


def same_sign(left: Decimal, right: Decimal) -> bool:
    return (left > 0 and right > 0) or (left < 0 and right < 0)


def close_side_for(position: Position) -> Side:
    if position.quantity > 0:
        return Side.SELL
    if position.quantity < 0:
        return Side.BUY
    raise ValueError("flat position has no close side")

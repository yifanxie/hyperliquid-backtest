from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field, field_validator, model_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal, require_positive


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"

    @classmethod
    def from_direction(cls, value: str) -> "Side":
        normalized = value.lower()
        if normalized in {"long", "buy"}:
            return cls.BUY
        if normalized in {"short", "sell"}:
            return cls.SELL
        raise ValueError(f"unknown side/direction: {value}")

    @property
    def signed_multiplier(self) -> Decimal:
        return Decimal("1") if self == Side.BUY else Decimal("-1")

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self == Side.BUY else Side.BUY


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"
    STOP_MARKET = "stop_market"
    STOP_LIMIT = "stop_limit"


class TimeInForce(StrEnum):
    GTC = "gtc"
    IOC = "ioc"
    ALO = "alo"


class LiquidityRole(StrEnum):
    MAKER = "maker"
    TAKER = "taker"


class OrderStatus(StrEnum):
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    TRIGGERED = "triggered"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    EXPIRED = "expired"
    MARGIN_CANCELED = "margin_canceled"
    LIQUIDATED = "liquidated"


class ExitReason(StrEnum):
    TAKE_PROFIT = "take_profit"
    STOP_LOSS = "stop_loss"
    MAX_HOLD = "max_hold"
    SIGNAL = "signal"
    END_OF_RUN = "end_of_run"
    LIQUIDATION = "liquidation"


class SizingSpec(StrictBaseModel):
    mode: str
    value: Decimal
    risk_pct: Decimal | None = None

    @field_validator("value", "risk_pct", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)


class ExitPlan(StrictBaseModel):
    take_profit_pct: Decimal | None = None
    stop_loss_pct: Decimal | None = None
    trailing_stop_pct: Decimal | None = None
    take_profit_price: Decimal | None = None
    stop_loss_price: Decimal | None = None

    @field_validator(
        "take_profit_pct",
        "stop_loss_pct",
        "trailing_stop_pct",
        "take_profit_price",
        "stop_loss_price",
        mode="before",
    )
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value in (None, ""):
            return None
        return parse_decimal(value)


class OrderIntent(StrictBaseModel):
    instrument_id: str
    side: Side
    order_type: OrderType = OrderType.MARKET
    quantity: Decimal | None = None
    sizing: SizingSpec | None = None
    limit_price: Decimal | None = None
    trigger_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.IOC
    fill_timing: Literal["next_bar_open", "same_bar_close"] | None = None
    reduce_only: bool = False
    exit_plan: ExitPlan | None = None
    client_order_id: str | None = None
    reason: str = "strategy"

    @field_validator("quantity", "limit_price", "trigger_price", mode="before")
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value in (None, ""):
            return None
        return parse_decimal(value)

    @model_validator(mode="after")
    def _validate_size_source(self) -> "OrderIntent":
        if self.quantity is None and self.sizing is None:
            raise ValueError("quantity or sizing is required")
        if self.quantity is not None and self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.order_type in {OrderType.LIMIT, OrderType.STOP_LIMIT} and self.limit_price is None:
            raise ValueError("limit order requires limit_price")
        if self.order_type in {OrderType.STOP_MARKET, OrderType.STOP_LIMIT} and self.trigger_price is None:
            raise ValueError("stop order requires trigger_price")
        return self


class PairLegIntent(StrictBaseModel):
    instrument_id: str
    side: Side
    quantity: Decimal | None = None
    sizing: SizingSpec | None = None
    hedge_ratio: Decimal = Decimal("1")

    @field_validator("quantity", "hedge_ratio", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)


class OrderGroupIntent(StrictBaseModel):
    legs: list[PairLegIntent] = Field(min_length=2, max_length=2)
    order_type: OrderType = OrderType.MARKET
    fill_policy: str = "independent"
    client_group_id: str | None = None
    reason: str = "pair_strategy"

    @model_validator(mode="after")
    def _validate_legs(self) -> "OrderGroupIntent":
        if self.legs[0].instrument_id == self.legs[1].instrument_id:
            raise ValueError("pair legs must use different instruments")
        return self


class Order(StrictBaseModel):
    order_id: str = Field(default_factory=lambda: f"ord_{uuid4().hex}")
    instrument_id: str
    side: Side
    order_type: OrderType
    quantity: Decimal
    remaining_quantity: Decimal
    limit_price: Decimal | None = None
    trigger_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.IOC
    fill_timing: Literal["next_bar_open", "same_bar_close"] = "next_bar_open"
    reduce_only: bool = False
    status: OrderStatus = OrderStatus.SUBMITTED
    client_order_id: str | None = None
    group_id: str | None = None
    reason: str = "strategy"
    created_at: int = 0
    updated_at: int = 0

    @field_validator("quantity", "remaining_quantity", "limit_price", "trigger_price", mode="before")
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)

    def transition(self, next_status: OrderStatus, timestamp: int) -> "Order":
        allowed = {
            OrderStatus.SUBMITTED: {OrderStatus.ACCEPTED, OrderStatus.REJECTED},
            OrderStatus.ACCEPTED: {
                OrderStatus.TRIGGERED,
                OrderStatus.PARTIALLY_FILLED,
                OrderStatus.FILLED,
                OrderStatus.CANCELED,
                OrderStatus.EXPIRED,
                OrderStatus.MARGIN_CANCELED,
                OrderStatus.LIQUIDATED,
            },
            OrderStatus.TRIGGERED: {
                OrderStatus.PARTIALLY_FILLED,
                OrderStatus.FILLED,
                OrderStatus.CANCELED,
                OrderStatus.EXPIRED,
            },
            OrderStatus.PARTIALLY_FILLED: {
                OrderStatus.PARTIALLY_FILLED,
                OrderStatus.FILLED,
                OrderStatus.CANCELED,
                OrderStatus.LIQUIDATED,
            },
        }
        if next_status != self.status and next_status not in allowed.get(self.status, set()):
            raise ValueError(f"invalid order transition {self.status} -> {next_status}")
        self.status = next_status
        self.updated_at = timestamp
        return self


class Fill(StrictBaseModel):
    fill_id: str = Field(default_factory=lambda: f"fill_{uuid4().hex}")
    order_id: str
    instrument_id: str
    timestamp: int
    side: Side
    quantity: Decimal
    price: Decimal
    liquidity: LiquidityRole
    fee_cashflow: Decimal
    realized_pnl: Decimal = Decimal("0")
    slippage: Decimal = Decimal("0")
    reason: str = "fill"

    @field_validator("quantity", "price", "fee_cashflow", "realized_pnl", "slippage", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

    @model_validator(mode="after")
    def _validate_positive_fill(self) -> "Fill":
        require_positive(self.quantity, "quantity")
        require_positive(self.price, "price")
        return self

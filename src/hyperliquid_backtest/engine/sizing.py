from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hyperliquid_backtest.domain.instruments import Instrument
from hyperliquid_backtest.domain.orders import ExitPlan, SizingSpec
from hyperliquid_backtest.domain.portfolio import Portfolio


@dataclass(frozen=True)
class SizingResult:
    quantity: Decimal
    rejected_reason: str | None = None

    @property
    def accepted(self) -> bool:
        return self.rejected_reason is None and self.quantity > 0


class PositionSizer:
    def size(
        self,
        spec: SizingSpec,
        *,
        instrument: Instrument,
        price: Decimal,
        portfolio: Portfolio,
        marks: dict[str, Decimal],
        leverage: int,
        exit_plan: ExitPlan | None = None,
    ) -> SizingResult:
        equity = portfolio.equity(marks)
        mode = spec.mode
        value = spec.value
        if price <= 0:
            return SizingResult(Decimal("0"), "price must be positive")
        if mode == "fixed_base":
            quantity = value
        elif mode == "fixed_notional":
            quantity = value / price
        elif mode == "equity_notional":
            quantity = (equity * value) / price
        elif mode == "fixed_margin":
            quantity = (value * Decimal(leverage)) / price
        elif mode == "equity_margin":
            quantity = (equity * value * Decimal(leverage)) / price
        elif mode == "risk":
            distance = risk_distance(price, exit_plan)
            if distance is None or distance <= 0:
                return SizingResult(Decimal("0"), "risk sizing requires stop loss distance")
            risk_amount = value if value > 1 else equity * value
            quantity = risk_amount / distance
        elif mode == "volatility_notional":
            # Value is expected to be a volatility-adjusted USDC notional supplied by the strategy.
            quantity = value / price
        else:
            return SizingResult(Decimal("0"), f"unsupported sizing mode: {mode}")

        quantity = instrument.quantize_size(abs(quantity))
        if quantity <= 0:
            return SizingResult(Decimal("0"), "quantity rounds to zero at instrument precision")
        if quantity * price < instrument.min_notional:
            return SizingResult(Decimal("0"), f"notional below minimum {instrument.min_notional}")
        return SizingResult(quantity)


def risk_distance(price: Decimal, exit_plan: ExitPlan | None) -> Decimal | None:
    if exit_plan is None:
        return None
    if exit_plan.stop_loss_price is not None:
        return abs(price - exit_plan.stop_loss_price)
    if exit_plan.stop_loss_pct is not None:
        return price * exit_plan.stop_loss_pct
    return None

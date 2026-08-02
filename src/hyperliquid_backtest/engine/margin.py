from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hyperliquid_backtest.domain.portfolio import Portfolio, Position


@dataclass(frozen=True)
class MarginAssessment:
    equity: Decimal
    gross_notional: Decimal
    initial_margin: Decimal
    maintenance_margin: Decimal
    available_margin: Decimal
    liquidating_instruments: list[str]

    @property
    def healthy(self) -> bool:
        return not self.liquidating_instruments and self.available_margin >= 0


class SimpleMarginModel:
    def __init__(self, maintenance_margin_rate: Decimal = Decimal("0.005")) -> None:
        self.maintenance_margin_rate = maintenance_margin_rate

    def initial_margin_for(self, quantity: Decimal, price: Decimal, leverage: int) -> Decimal:
        return abs(quantity) * price / Decimal(leverage)

    def maintenance_margin_for(self, quantity: Decimal, price: Decimal) -> Decimal:
        return abs(quantity) * price * self.maintenance_margin_rate

    def assess(self, portfolio: Portfolio, marks: dict[str, Decimal]) -> MarginAssessment:
        equity = portfolio.equity(marks)
        gross = portfolio.gross_notional(marks)
        initial = sum(
            abs(position.quantity) * marks[instrument_id] / Decimal(position.leverage)
            for instrument_id, position in portfolio.positions.items()
            if instrument_id in marks
        )
        maintenance = sum(
            self.maintenance_margin_for(position.quantity, marks[instrument_id])
            for instrument_id, position in portfolio.positions.items()
            if instrument_id in marks
        )
        liquidating = []
        if gross > 0 and equity <= maintenance:
            liquidating = [
                instrument_id
                for instrument_id, position in portfolio.positions.items()
                if not position.is_flat and instrument_id in marks
            ]
        return MarginAssessment(
            equity=equity,
            gross_notional=gross,
            initial_margin=initial,
            maintenance_margin=maintenance,
            available_margin=equity - initial,
            liquidating_instruments=liquidating,
        )

    def can_open(
        self,
        portfolio: Portfolio,
        marks: dict[str, Decimal],
        instrument_id: str,
        signed_quantity_delta: Decimal,
        price: Decimal,
        leverage: int,
    ) -> tuple[bool, str | None]:
        position = portfolio.positions.get(instrument_id)
        current_qty = position.quantity if position else Decimal("0")
        projected = Portfolio(
            initial_balance=portfolio.initial_balance,
            cash=portfolio.cash,
            positions={key: value.model_copy(deep=True) for key, value in portfolio.positions.items()},
        )
        projected_position = projected.position(instrument_id, leverage=leverage)
        projected_position.quantity = current_qty + signed_quantity_delta
        if projected_position.quantity == 0:
            projected_position.average_entry_price = Decimal("0")
        elif projected_position.average_entry_price == 0:
            projected_position.average_entry_price = price
        projected_marks = {**marks, instrument_id: price}
        assessment = self.assess(projected, projected_marks)
        if assessment.available_margin < 0:
            return False, "insufficient available margin"
        return True, None

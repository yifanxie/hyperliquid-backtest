from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from hyperliquid_backtest.domain.orders import ExitPlan, ExitReason, OrderIntent, Side, SizingSpec
from hyperliquid_backtest.domain.portfolio import close_side_for
from hyperliquid_backtest.strategies.protocol import BaseStrategy, StrategyContext


class NumeraiCryptoWeeklyTopStrategy(BaseStrategy):
    """Trade the highest-ranked available Numerai Crypto token each week.

    Entries are submitted on the signal day and fill on the following daily
    bar open. Exits are submitted after the daily close and fill on that same
    close, which keeps the strategy's close-only exit rule separate from the
    engine's default intrabar high/low exit model.
    """

    def __init__(
        self,
        *,
        signal_lag_days: int = 1,
        first_entry_date: str,
        entry_schedule: str = "every_7_calendar_days",
        entry_side: str = "long",
        allow_overlapping_positions: bool = True,
        entry_sizing: str = "use_config",
        max_hold_days: int = 28,
        exit_evaluation: str = "daily_close",
        selected_instruments_by_entry_date: dict[str, str] | None = None,
        take_profit_pct: Decimal | None = None,
        stop_loss_pct: Decimal | None = None,
        **_: Any,
    ) -> None:
        if signal_lag_days != 1:
            raise ValueError("the current daily strategy requires signal_lag_days=1")
        if entry_schedule != "every_7_calendar_days":
            raise ValueError("the current strategy requires entry_schedule=every_7_calendar_days")
        if entry_sizing != "use_config":
            raise ValueError("the current strategy requires entry_sizing=use_config")
        if exit_evaluation != "daily_close":
            raise ValueError("the current strategy requires exit_evaluation=daily_close")
        if max_hold_days <= 0:
            raise ValueError("max_hold_days must be positive")

        self.first_entry_date = _parse_date(first_entry_date, "first_entry_date")
        self.entry_side = Side.from_direction(entry_side)
        if self.entry_side != Side.BUY:
            raise ValueError("the current Numerai strategy supports long entries only")
        self.allow_overlapping_positions = allow_overlapping_positions
        self.max_hold_days = max_hold_days
        self.take_profit_pct = _optional_decimal(take_profit_pct)
        self.stop_loss_pct = _optional_decimal(stop_loss_pct)
        self.selected_by_entry_date = {
            date.fromisoformat(key): value
            for key, value in (selected_instruments_by_entry_date or {}).items()
        }
        self.pending_entry_dates: dict[str, date] = {}
        self.entry_dates: dict[str, date] = {}
        self.exit_sent: set[str] = set()

    def on_market_frame(self, context: StrategyContext, frame) -> list[OrderIntent]:
        current_date = datetime.fromtimestamp(frame.timestamp / 1000, tz=UTC).date()
        self._sync_entry_dates(context)
        intents: list[OrderIntent] = []

        for instrument_id, position in list(context.portfolio.positions.items()):
            if position.is_flat or instrument_id not in frame.candles:
                continue
            if instrument_id in self.exit_sent:
                continue
            entry_date = self.entry_dates.get(instrument_id)
            if entry_date is None:
                continue
            reason = self._exit_reason(position.average_entry_price, frame.candles[instrument_id].close, current_date, entry_date)
            if reason is not None:
                self.exit_sent.add(instrument_id)
                intents.append(
                    OrderIntent(
                        instrument_id=instrument_id,
                        side=close_side_for(position),
                        quantity=abs(position.quantity),
                        reduce_only=True,
                        fill_timing="same_bar_close",
                        reason=reason,
                    )
                )

        next_entry_date = current_date + timedelta(days=1)
        instrument_id = self.selected_by_entry_date.get(next_entry_date)
        if instrument_id is not None:
            position = context.portfolio.positions.get(instrument_id)
            if position is None or position.is_flat or self.allow_overlapping_positions:
                if instrument_id in frame.candles:
                    if instrument_id in self.exit_sent:
                        self.entry_dates.pop(instrument_id, None)
                        self.exit_sent.discard(instrument_id)
                    self.pending_entry_dates.setdefault(instrument_id, next_entry_date)
                    intents.append(
                        OrderIntent(
                            instrument_id=instrument_id,
                            side=self.entry_side,
                            sizing=SizingSpec(mode="use_config", value=Decimal("1")),
                            exit_plan=ExitPlan(),
                            reason="numerai_weekly_entry",
                        )
                    )
        return intents

    def _sync_entry_dates(self, context: StrategyContext) -> None:
        for instrument_id in list(self.entry_dates):
            position = context.portfolio.positions.get(instrument_id)
            if position is None or position.is_flat:
                self.entry_dates.pop(instrument_id, None)
                self.exit_sent.discard(instrument_id)
        for instrument_id, entry_date in list(self.pending_entry_dates.items()):
            position = context.portfolio.positions.get(instrument_id)
            if position is not None and not position.is_flat:
                self.entry_dates.setdefault(instrument_id, entry_date)
                self.pending_entry_dates.pop(instrument_id, None)

    def _exit_reason(
        self,
        entry_price: Decimal,
        close_price: Decimal,
        current_date: date,
        entry_date: date,
    ) -> str | None:
        if self.take_profit_pct is not None and close_price >= entry_price * (Decimal("1") + self.take_profit_pct):
            return ExitReason.TAKE_PROFIT.value
        if self.stop_loss_pct is not None and close_price <= entry_price * (Decimal("1") - self.stop_loss_pct):
            return ExitReason.STOP_LOSS.value
        if current_date >= entry_date + timedelta(days=self.max_hold_days - 1):
            return ExitReason.MAX_HOLD.value
        return None


def _parse_date(value: str, field_name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO date") from exc


def _optional_decimal(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    return Decimal(str(value))

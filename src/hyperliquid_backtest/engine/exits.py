from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from hyperliquid_backtest.domain.market_events import Candle
from hyperliquid_backtest.domain.orders import ExitPlan, ExitReason, Side
from hyperliquid_backtest.domain.portfolio import Position


@dataclass
class ExitSignal:
    side: Side
    quantity: Decimal
    price: Decimal
    reason: ExitReason


def config_exit_plan(
    take_profit_pct: Decimal | None,
    stop_loss_pct: Decimal | None,
    trailing_stop_pct: Decimal | None = None,
) -> ExitPlan | None:
    if take_profit_pct is None and stop_loss_pct is None and trailing_stop_pct is None:
        return None
    return ExitPlan(
        take_profit_pct=take_profit_pct,
        stop_loss_pct=stop_loss_pct,
        trailing_stop_pct=trailing_stop_pct,
    )


class PositionExitModel:
    def __init__(self, intrabar_policy: str = "pessimistic") -> None:
        self.intrabar_policy = intrabar_policy
        self.trailing_anchors: dict[str, Decimal] = {}

    def evaluate(
        self,
        position: Position,
        candle: Candle,
        plan: ExitPlan | None,
    ) -> ExitSignal | None:
        if position.is_flat or plan is None:
            return None

        side_to_close = Side.SELL if position.quantity > 0 else Side.BUY
        entry = position.average_entry_price
        is_long = position.quantity > 0
        take_profit = plan.take_profit_price
        stop_loss = plan.stop_loss_price

        if take_profit is None and plan.take_profit_pct is not None:
            take_profit = entry * (
                Decimal("1") + plan.take_profit_pct if is_long else Decimal("1") - plan.take_profit_pct
            )
        if stop_loss is None and plan.stop_loss_pct is not None:
            stop_loss = entry * (
                Decimal("1") - plan.stop_loss_pct if is_long else Decimal("1") + plan.stop_loss_pct
            )
        if plan.trailing_stop_pct is not None:
            stop_loss = self._trailing_stop(position, candle, plan.trailing_stop_pct, stop_loss)

        tp_hit = False
        sl_hit = False
        if take_profit is not None:
            tp_hit = candle.high >= take_profit if is_long else candle.low <= take_profit
        if stop_loss is not None:
            sl_hit = candle.low <= stop_loss if is_long else candle.high >= stop_loss

        if tp_hit and sl_hit:
            return self._resolve_ambiguous(side_to_close, abs(position.quantity), take_profit, stop_loss, is_long)
        if sl_hit and stop_loss is not None:
            return ExitSignal(side_to_close, abs(position.quantity), stop_loss, ExitReason.STOP_LOSS)
        if tp_hit and take_profit is not None:
            return ExitSignal(side_to_close, abs(position.quantity), take_profit, ExitReason.TAKE_PROFIT)
        return None

    def _resolve_ambiguous(
        self,
        side: Side,
        quantity: Decimal,
        take_profit: Decimal | None,
        stop_loss: Decimal | None,
        is_long: bool,
    ) -> ExitSignal | None:
        if self.intrabar_policy == "reject":
            return None
        if self.intrabar_policy == "optimistic" and take_profit is not None:
            return ExitSignal(side, quantity, take_profit, ExitReason.TAKE_PROFIT)
        if self.intrabar_policy == "nearest":
            # Bar-only data cannot know the path; nearest uses the open-side adverse case.
            chosen = stop_loss if stop_loss is not None else take_profit
            reason = ExitReason.STOP_LOSS if chosen == stop_loss else ExitReason.TAKE_PROFIT
            return ExitSignal(side, quantity, chosen, reason) if chosen is not None else None
        chosen = stop_loss if stop_loss is not None else take_profit
        reason = ExitReason.STOP_LOSS if chosen == stop_loss else ExitReason.TAKE_PROFIT
        return ExitSignal(side, quantity, chosen, reason) if chosen is not None else None

    def _trailing_stop(
        self,
        position: Position,
        candle: Candle,
        trailing_pct: Decimal,
        explicit_stop: Decimal | None,
    ) -> Decimal:
        instrument_id = position.instrument_id
        if position.quantity > 0:
            anchor = max(self.trailing_anchors.get(instrument_id, candle.high), candle.high)
            self.trailing_anchors[instrument_id] = anchor
            trailing_stop = anchor * (Decimal("1") - trailing_pct)
            return max(explicit_stop, trailing_stop) if explicit_stop is not None else trailing_stop
        anchor = min(self.trailing_anchors.get(instrument_id, candle.low), candle.low)
        self.trailing_anchors[instrument_id] = anchor
        trailing_stop = anchor * (Decimal("1") + trailing_pct)
        return min(explicit_stop, trailing_stop) if explicit_stop is not None else trailing_stop

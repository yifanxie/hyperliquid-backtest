from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Iterable

from pydantic import Field, field_validator

from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.storage import stable_hash
from hyperliquid_backtest.domain.common import DECIMAL_ZERO, StrictBaseModel, bps_to_rate, parse_decimal
from hyperliquid_backtest.domain.errors import ConfigError
from hyperliquid_backtest.domain.instruments import Instrument
from hyperliquid_backtest.domain.ledger import LedgerEntry, LedgerEntryType
from hyperliquid_backtest.domain.market_events import Candle, FundingRate, MarketFrame
from hyperliquid_backtest.domain.orders import (
    ExitReason,
    Fill,
    LiquidityRole,
    Order,
    OrderGroupIntent,
    OrderIntent,
    OrderStatus,
    OrderType,
    Side,
    SizingSpec,
)
from hyperliquid_backtest.domain.portfolio import Portfolio, close_side_for
from hyperliquid_backtest.engine.exits import PositionExitModel, config_exit_plan
from hyperliquid_backtest.engine.fees import StaticFeeModel
from hyperliquid_backtest.engine.funding import HourlyFundingModel
from hyperliquid_backtest.engine.margin import SimpleMarginModel
from hyperliquid_backtest.engine.sizing import PositionSizer
from hyperliquid_backtest.engine.slippage import apply_slippage
from hyperliquid_backtest.strategies.protocol import Strategy, StrategyContext
from hyperliquid_backtest.strategies.registry import StrategyRegistry, default_registry


class EquityPoint(StrictBaseModel):
    timestamp: int
    equity: Decimal
    cash: Decimal
    gross_notional: Decimal
    maintenance_margin: Decimal
    available_margin: Decimal

    @field_validator("equity", "cash", "gross_notional", "maintenance_margin", "available_margin", mode="before")
    @classmethod
    def _parse_decimal(cls, value):
        return parse_decimal(value)


class BacktestSummary(StrictBaseModel):
    run_id: str
    run_name: str
    start_ms: int
    end_ms: int
    initial_balance: Decimal
    final_equity: Decimal
    net_pnl: Decimal
    net_return: Decimal
    max_drawdown: Decimal
    total_fees: Decimal
    total_funding: Decimal
    total_realized_pnl: Decimal
    trades: int
    winning_trades: int
    losing_trades: int
    approximations: list[str] = Field(default_factory=list)

    @field_validator(
        "initial_balance",
        "final_equity",
        "net_pnl",
        "net_return",
        "max_drawdown",
        "total_fees",
        "total_funding",
        "total_realized_pnl",
        mode="before",
    )
    @classmethod
    def _parse_decimal(cls, value):
        return parse_decimal(value)


@dataclass
class BacktestEngineResult:
    run_id: str
    manifest: dict[str, object]
    summary: BacktestSummary
    orders: list[Order]
    fills: list[Fill]
    ledger: list[LedgerEntry]
    equity_curve: list[EquityPoint]
    logs: list[dict[str, object]] = field(default_factory=list)


class BacktestEngine:
    def __init__(
        self,
        config: BacktestConfig,
        *,
        instruments: dict[str, Instrument] | None = None,
        registry: StrategyRegistry | None = None,
    ) -> None:
        self.config = config
        self.instruments = instruments or {
            instrument_id: _instrument_from_id(instrument_id)
            for instrument_id in self.config.data.instruments
        }
        self.registry = registry or default_registry()
        instrument_metadata = config.strategy.params.get("resolved_instrument_metadata", {})
        self.instruments = self.instruments | {
            instrument_id: Instrument.model_validate(metadata)
            for instrument_id, metadata in instrument_metadata.items()
        }
        strategy_params = dict(config.strategy.params)
        if config.strategy.name == "numerai_crypto_weekly_top":
            strategy_params.setdefault("take_profit_pct", config.risk.take_profit_pct)
            strategy_params.setdefault("stop_loss_pct", config.risk.stop_loss_pct)
        self.strategy = self.registry.create(config.strategy.name, strategy_params)
        self.fee_model = StaticFeeModel(config.costs.maker_fee_bps, config.costs.taker_fee_bps)
        self.funding_model = HourlyFundingModel()
        self.margin_model = SimpleMarginModel()
        self.sizer = PositionSizer()
        self.exit_model = PositionExitModel(config.execution.intrabar_policy)

        self.portfolio = Portfolio.with_balance(config.account.initial_balance)
        self.orders: list[Order] = []
        self.fills: list[Fill] = []
        self.ledger: list[LedgerEntry] = []
        self.equity_curve: list[EquityPoint] = []
        self.logs: list[dict[str, object]] = []
        self.pending_orders: list[Order] = []
        self.order_exit_plans: dict[str, object] = {}
        self.position_exit_plans: dict[str, object] = {}
        self._order_seq = 0
        self._fill_seq = 0
        self._ledger_seq = 0

    def run(self, candles: Iterable[Candle], funding: Iterable[FundingRate] | None = None) -> BacktestEngineResult:
        ordered_candles = sorted(candles, key=lambda item: (item.open_time, item.instrument_id))
        if not ordered_candles:
            raise ConfigError("no candles available for requested backtest")

        candle_groups: dict[int, dict[str, Candle]] = defaultdict(dict)
        for candle in ordered_candles:
            candle_groups[candle.open_time][candle.instrument_id] = candle

        funding_by_time: dict[int, list[FundingRate]] = defaultdict(list)
        for rate in sorted(funding or [], key=lambda item: item.timestamp):
            funding_by_time[rate.timestamp].append(rate)

        marks: dict[str, Decimal] = {}
        context = StrategyContext(portfolio=self.portfolio, marks=marks)
        self.strategy.on_start(context)

        for timestamp in sorted(candle_groups):
            frame = MarketFrame(timestamp=timestamp, candles=candle_groups[timestamp])
            marks.update({instrument_id: candle.close for instrument_id, candle in frame.candles.items()})

            self._apply_due_funding(timestamp, funding_by_time, frame, marks)
            self._fill_pending_orders(frame, marks, fill_timing="next_bar_open")
            self._check_liquidations(frame, marks)
            self._check_position_exits(frame, marks)
            self._record_equity(timestamp, marks)

            intents = self.strategy.on_market_frame(context, frame)
            self._submit_intents(intents, frame, marks)
            close_fills = self._fill_pending_orders(
                frame,
                marks,
                use_close=True,
                fill_timing="same_bar_close",
            )
            if close_fills or self.config.execution.fill_timing == "same_bar_close":
                self._record_equity(frame.timestamp, marks)

        if self.config.execution.end_of_run == "force_close":
            last_frame = MarketFrame(
                timestamp=ordered_candles[-1].close_time,
                candles=candle_groups[ordered_candles[-1].open_time],
            )
            marks.update({instrument_id: candle.close for instrument_id, candle in last_frame.candles.items()})
            self._force_close(last_frame, marks)
            self._record_equity(last_frame.timestamp, marks)

        self.strategy.on_finish(context)
        summary = self._summary(ordered_candles, marks)
        manifest = self._manifest(summary, ordered_candles)
        return BacktestEngineResult(
            run_id=summary.run_id,
            manifest=manifest,
            summary=summary,
            orders=self.orders,
            fills=self.fills,
            ledger=self.ledger,
            equity_curve=self.equity_curve,
            logs=self.logs,
        )

    def _submit_intents(
        self,
        intents: list[OrderIntent | OrderGroupIntent],
        frame: MarketFrame,
        marks: dict[str, Decimal],
    ) -> None:
        for intent in intents:
            if isinstance(intent, OrderGroupIntent):
                group_id = intent.client_group_id or self._next_id("grp")
                for leg in intent.legs:
                    spec = leg.sizing
                    if spec is not None and spec.mode == "use_config":
                        spec = _scaled_sizing(self.config.sizing, leg.hedge_ratio)
                    self._submit_order_intent(
                        OrderIntent(
                            instrument_id=leg.instrument_id,
                            side=leg.side,
                            order_type=intent.order_type,
                            quantity=leg.quantity,
                            sizing=spec,
                            reason=intent.reason,
                        ),
                        frame,
                        marks,
                        group_id=group_id,
                    )
                continue
            if intent.sizing is not None and intent.sizing.mode == "use_config":
                intent.sizing = SizingSpec(
                    mode=self.config.sizing.mode,
                    value=self.config.sizing.value,
                    risk_pct=self.config.sizing.risk_pct,
                )
            self._submit_order_intent(intent, frame, marks)

    def _submit_order_intent(
        self,
        intent: OrderIntent,
        frame: MarketFrame,
        marks: dict[str, Decimal],
        *,
        group_id: str | None = None,
    ) -> None:
        instrument = self.instruments.get(intent.instrument_id) or _instrument_from_id(intent.instrument_id)
        self.instruments[instrument.instrument_id] = instrument
        price = marks.get(intent.instrument_id)
        if price is None and intent.instrument_id in frame.candles:
            price = frame.candles[intent.instrument_id].close
        if price is None:
            self._reject_intent(intent, frame.timestamp, "missing mark price", group_id)
            return

        exit_plan = intent.exit_plan
        if exit_plan is None:
            exit_plan = config_exit_plan(
                self.config.risk.take_profit_pct,
                self.config.risk.stop_loss_pct,
                self.config.risk.trailing_stop_pct,
            )

        if intent.quantity is not None:
            quantity = instrument.quantize_size(abs(intent.quantity))
        else:
            sizing = intent.sizing or SizingSpec(mode=self.config.sizing.mode, value=self.config.sizing.value)
            sizing_result = self.sizer.size(
                sizing,
                instrument=instrument,
                price=price,
                portfolio=self.portfolio,
                marks=marks,
                leverage=self.config.account.leverage,
                exit_plan=exit_plan,
            )
            if not sizing_result.accepted:
                self._reject_intent(intent, frame.timestamp, sizing_result.rejected_reason or "size rejected", group_id)
                return
            quantity = sizing_result.quantity

        if quantity <= 0:
            self._reject_intent(intent, frame.timestamp, "quantity rounds to zero", group_id)
            return

        position = self.portfolio.positions.get(intent.instrument_id)
        if intent.reduce_only:
            if position is None or position.is_flat:
                self._reject_intent(intent, frame.timestamp, "reduce-only order has no position", group_id)
                return
            if intent.side.signed_multiplier == (Decimal("1") if position.quantity > 0 else Decimal("-1")):
                self._reject_intent(intent, frame.timestamp, "reduce-only order would increase exposure", group_id)
                return
            quantity = min(quantity, abs(position.quantity))

        validation_price = price
        if intent.order_type in {OrderType.MARKET, OrderType.STOP_MARKET}:
            validation_price = instrument.quantize_price(price)
        validation_errors = instrument.validate_order(
            validation_price,
            quantity,
            self.config.account.leverage,
            self.config.account.margin_mode,
        )
        validation_errors = [
            error for error in validation_errors if not (intent.reduce_only and error.startswith("notional below"))
        ]
        if validation_errors:
            self._reject_intent(intent, frame.timestamp, "; ".join(validation_errors), group_id)
            return

        signed_delta = quantity * intent.side.signed_multiplier
        if not intent.reduce_only:
            can_open, reason = self.margin_model.can_open(
                self.portfolio,
                marks,
                intent.instrument_id,
                signed_delta,
                price,
                self.config.account.leverage,
            )
            if not can_open:
                self._reject_intent(intent, frame.timestamp, reason or "margin rejected", group_id)
                return

        order = Order(
            order_id=self._next_id("ord"),
            instrument_id=intent.instrument_id,
            side=intent.side,
            order_type=intent.order_type,
            quantity=quantity,
            remaining_quantity=quantity,
            limit_price=intent.limit_price,
            trigger_price=intent.trigger_price,
            time_in_force=intent.time_in_force,
            fill_timing=intent.fill_timing or self.config.execution.fill_timing,
            reduce_only=intent.reduce_only,
            client_order_id=intent.client_order_id,
            group_id=group_id,
            reason=intent.reason,
            created_at=frame.timestamp,
            updated_at=frame.timestamp,
        )
        order.transition(OrderStatus.ACCEPTED, frame.timestamp)
        self.orders.append(order)
        self.pending_orders.append(order)
        if exit_plan is not None and not intent.reduce_only:
            self.order_exit_plans[order.order_id] = exit_plan
        self.logs.append({"timestamp": frame.timestamp, "event": "order_accepted", "order_id": order.order_id})

    def _reject_intent(
        self,
        intent: OrderIntent,
        timestamp: int,
        reason: str,
        group_id: str | None,
    ) -> None:
        quantity = intent.quantity or Decimal("0")
        order = Order(
            order_id=self._next_id("ord"),
            instrument_id=intent.instrument_id,
            side=intent.side,
            order_type=intent.order_type,
            quantity=abs(quantity),
            remaining_quantity=abs(quantity),
            limit_price=intent.limit_price,
            trigger_price=intent.trigger_price,
            time_in_force=intent.time_in_force,
            fill_timing=intent.fill_timing or self.config.execution.fill_timing,
            reduce_only=intent.reduce_only,
            client_order_id=intent.client_order_id,
            group_id=group_id,
            reason=reason,
            created_at=timestamp,
            updated_at=timestamp,
        )
        order.transition(OrderStatus.REJECTED, timestamp)
        self.orders.append(order)
        self.logs.append({"timestamp": timestamp, "event": "order_rejected", "reason": reason})

    def _fill_pending_orders(
        self,
        frame: MarketFrame,
        marks: dict[str, Decimal],
        *,
        use_close: bool = False,
        fill_timing: str | None = None,
    ) -> int:
        still_pending: list[Order] = []
        filled_count = 0
        for order in self.pending_orders:
            candle = frame.candles.get(order.instrument_id)
            if candle is None:
                still_pending.append(order)
                continue
            if fill_timing is not None and order.fill_timing != fill_timing:
                still_pending.append(order)
                continue
            if use_close and order.created_at != frame.timestamp:
                still_pending.append(order)
                continue
            if not use_close and order.created_at >= frame.timestamp:
                still_pending.append(order)
                continue
            fill_price = self._match_order(order, candle, use_close=use_close)
            if fill_price is None:
                still_pending.append(order)
                continue
            self._apply_fill(order, candle.close_time if use_close else candle.open_time, fill_price, marks)
            filled_count += 1
        self.pending_orders = still_pending
        return filled_count

    def _match_order(self, order: Order, candle: Candle, *, use_close: bool) -> Decimal | None:
        liquidity = LiquidityRole.TAKER
        if order.order_type == OrderType.MARKET:
            base_price = candle.close if use_close else candle.open
            return apply_slippage(base_price, order.side, self.config.execution.slippage_bps)
        if order.order_type == OrderType.LIMIT and order.limit_price is not None:
            touched = candle.low <= order.limit_price if order.side == Side.BUY else candle.high >= order.limit_price
            if not touched:
                return None
            liquidity = LiquidityRole.MAKER
            return order.limit_price
        if order.order_type in {OrderType.STOP_MARKET, OrderType.STOP_LIMIT} and order.trigger_price is not None:
            triggered = candle.high >= order.trigger_price if order.side == Side.BUY else candle.low <= order.trigger_price
            if not triggered:
                return None
            order.transition(OrderStatus.TRIGGERED, candle.open_time)
            if order.order_type == OrderType.STOP_LIMIT and order.limit_price is not None:
                return order.limit_price
            return apply_slippage(order.trigger_price, order.side, self.config.execution.slippage_bps)
        return None

    def _apply_fill(
        self,
        order: Order,
        timestamp: int,
        price: Decimal,
        marks: dict[str, Decimal],
        *,
        reason_override: str | None = None,
        liquidity: LiquidityRole | None = None,
    ) -> Fill:
        fill_quantity = order.remaining_quantity
        chosen_liquidity = liquidity or (
            LiquidityRole.MAKER if order.order_type == OrderType.LIMIT else LiquidityRole.TAKER
        )
        fee = self.fee_model.cashflow_for(price, fill_quantity, chosen_liquidity)
        position = self.portfolio.position(
            order.instrument_id,
            leverage=self.config.account.leverage,
            margin_mode=self.config.account.margin_mode,
        )
        fill = Fill(
            fill_id=self._next_id("fill"),
            order_id=order.order_id,
            instrument_id=order.instrument_id,
            timestamp=timestamp,
            side=order.side,
            quantity=fill_quantity,
            price=price,
            liquidity=chosen_liquidity,
            fee_cashflow=fee,
            reason=reason_override or order.reason,
        )
        realized = position.apply_fill(fill)
        fill.realized_pnl = realized
        self.fills.append(fill)
        self._post_cashflow(timestamp, LedgerEntryType.REALIZED_PNL, realized, order.instrument_id, order.order_id, fill.fill_id, "realized_pnl")
        self._post_cashflow(timestamp, LedgerEntryType.FEE, fee, order.instrument_id, order.order_id, fill.fill_id, "trading_fee")
        order.remaining_quantity = Decimal("0")
        order.transition(OrderStatus.FILLED, timestamp)
        if order.order_id in self.order_exit_plans and not position.is_flat:
            self.position_exit_plans[order.instrument_id] = self.order_exit_plans[order.order_id]
        if position.is_flat:
            self.position_exit_plans.pop(order.instrument_id, None)
        marks[order.instrument_id] = price
        self.logs.append({"timestamp": timestamp, "event": "fill", "fill_id": fill.fill_id})
        return fill

    def _apply_due_funding(
        self,
        timestamp: int,
        funding_by_time: dict[int, list[FundingRate]],
        frame: MarketFrame,
        marks: dict[str, Decimal],
    ) -> None:
        if not self.config.costs.funding:
            return
        due_times = [funding_time for funding_time in funding_by_time if funding_time <= timestamp]
        for funding_time in sorted(due_times):
            for rate in funding_by_time.pop(funding_time):
                position = self.portfolio.positions.get(rate.instrument_id)
                if position is None or position.is_flat:
                    continue
                fallback = marks.get(rate.instrument_id)
                if fallback is None and rate.instrument_id in frame.candles:
                    fallback = frame.candles[rate.instrument_id].close
                if fallback is None:
                    if self.config.data.strict:
                        raise ConfigError(f"missing oracle fallback for funding {rate.instrument_id}")
                    continue
                cashflow = self.funding_model.cashflow(position, rate, fallback)
                self._post_cashflow(
                    funding_time,
                    LedgerEntryType.FUNDING,
                    cashflow,
                    rate.instrument_id,
                    None,
                    None,
                    "hourly_funding",
                )

    def _check_position_exits(self, frame: MarketFrame, marks: dict[str, Decimal]) -> None:
        for instrument_id, position in list(self.portfolio.positions.items()):
            if position.is_flat or instrument_id not in frame.candles:
                continue
            signal = self.exit_model.evaluate(
                position,
                frame.candles[instrument_id],
                self.position_exit_plans.get(instrument_id),
            )
            if signal is None:
                continue
            order = Order(
                order_id=self._next_id("ord"),
                instrument_id=instrument_id,
                side=signal.side,
                order_type=OrderType.MARKET,
                quantity=signal.quantity,
                remaining_quantity=signal.quantity,
                reduce_only=True,
                status=OrderStatus.ACCEPTED,
                reason=signal.reason.value,
                created_at=frame.timestamp,
                updated_at=frame.timestamp,
            )
            self.orders.append(order)
            self._apply_fill(
                order,
                frame.candles[instrument_id].close_time,
                signal.price,
                marks,
                reason_override=signal.reason.value,
            )

    def _check_liquidations(self, frame: MarketFrame, marks: dict[str, Decimal]) -> None:
        if not self.config.risk.liquidation:
            return
        assessment = self.margin_model.assess(self.portfolio, marks)
        for instrument_id in assessment.liquidating_instruments:
            position = self.portfolio.positions[instrument_id]
            candle = frame.candles.get(instrument_id)
            if candle is None or position.is_flat:
                continue
            order = Order(
                order_id=self._next_id("ord"),
                instrument_id=instrument_id,
                side=close_side_for(position),
                order_type=OrderType.MARKET,
                quantity=abs(position.quantity),
                remaining_quantity=abs(position.quantity),
                reduce_only=True,
                status=OrderStatus.ACCEPTED,
                reason=ExitReason.LIQUIDATION.value,
                created_at=frame.timestamp,
                updated_at=frame.timestamp,
            )
            self.orders.append(order)
            liquidation_price = apply_slippage(candle.close, order.side, self.config.execution.slippage_bps)
            self._apply_fill(
                order,
                candle.close_time,
                liquidation_price,
                marks,
                reason_override=ExitReason.LIQUIDATION.value,
            )
            order.transition(OrderStatus.LIQUIDATED, candle.close_time)
            self._post_cashflow(
                candle.close_time,
                LedgerEntryType.LIQUIDATION,
                Decimal("0"),
                instrument_id,
                order.order_id,
                None,
                "full_close_approximation",
            )

    def _force_close(self, frame: MarketFrame, marks: dict[str, Decimal]) -> None:
        for instrument_id, position in list(self.portfolio.positions.items()):
            if position.is_flat or instrument_id not in frame.candles:
                continue
            candle = frame.candles[instrument_id]
            order = Order(
                order_id=self._next_id("ord"),
                instrument_id=instrument_id,
                side=close_side_for(position),
                order_type=OrderType.MARKET,
                quantity=abs(position.quantity),
                remaining_quantity=abs(position.quantity),
                reduce_only=True,
                status=OrderStatus.ACCEPTED,
                reason=ExitReason.END_OF_RUN.value,
                created_at=frame.timestamp,
                updated_at=frame.timestamp,
            )
            self.orders.append(order)
            self._apply_fill(
                order,
                candle.close_time,
                apply_slippage(candle.close, order.side, self.config.execution.slippage_bps),
                marks,
                reason_override=ExitReason.END_OF_RUN.value,
            )

    def _post_cashflow(
        self,
        timestamp: int,
        entry_type: LedgerEntryType,
        amount: Decimal,
        instrument_id: str | None,
        order_id: str | None,
        fill_id: str | None,
        reason: str,
    ) -> None:
        if amount != 0:
            self.portfolio.apply_cashflow(amount)
        self.ledger.append(
            LedgerEntry(
                entry_id=self._next_id("led"),
                timestamp=timestamp,
                entry_type=entry_type,
                amount=amount,
                balance_after=self.portfolio.cash,
                instrument_id=instrument_id,
                order_id=order_id,
                fill_id=fill_id,
                reason=reason,
            )
        )

    def _record_equity(self, timestamp: int, marks: dict[str, Decimal]) -> None:
        assessment = self.margin_model.assess(self.portfolio, marks)
        self.equity_curve.append(
            EquityPoint(
                timestamp=timestamp,
                equity=assessment.equity,
                cash=self.portfolio.cash,
                gross_notional=assessment.gross_notional,
                maintenance_margin=assessment.maintenance_margin,
                available_margin=assessment.available_margin,
            )
        )

    def _summary(self, candles: list[Candle], marks: dict[str, Decimal]) -> BacktestSummary:
        final_equity = self.portfolio.equity(marks)
        net_pnl = final_equity - self.config.account.initial_balance
        total_fees = sum(
            entry.amount for entry in self.ledger if entry.entry_type == LedgerEntryType.FEE
        )
        total_funding = sum(
            entry.amount for entry in self.ledger if entry.entry_type == LedgerEntryType.FUNDING
        )
        total_realized = sum(
            entry.amount for entry in self.ledger if entry.entry_type == LedgerEntryType.REALIZED_PNL
        )
        realized_fills = [fill for fill in self.fills if fill.realized_pnl != 0]
        run_seed = {
            "config": self.config.model_dump(mode="json", exclude_none=True),
            "candles": [candle.model_dump(mode="json") for candle in candles],
            "funding": [entry.model_dump(mode="json") for entry in self.ledger if entry.entry_type == LedgerEntryType.FUNDING],
        }
        run_id = f"run_{stable_hash(run_seed)[:16]}"
        approximations = [
            "bar_fidelity",
            f"intrabar_{self.config.execution.intrabar_policy}",
            "full_close_liquidation_approximation",
            "static_fee_schedule",
        ]
        if self.config.strategy.name == "numerai_crypto_weekly_top":
            approximations.extend(
                [
                    "numerai_rank_fallback",
                    "hyperliquid_candle_availability_proxy",
                    "daily_close_exit_policy",
                    "same_symbol_position_aggregation",
                ]
            )
        return BacktestSummary(
            run_id=run_id,
            run_name=self.config.run_name,
            start_ms=min(candle.open_time for candle in candles),
            end_ms=max(candle.close_time for candle in candles),
            initial_balance=self.config.account.initial_balance,
            final_equity=final_equity,
            net_pnl=net_pnl,
            net_return=net_pnl / self.config.account.initial_balance,
            max_drawdown=self._max_drawdown(),
            total_fees=total_fees,
            total_funding=total_funding,
            total_realized_pnl=total_realized,
            trades=len(self.fills),
            winning_trades=sum(1 for fill in realized_fills if fill.realized_pnl > 0),
            losing_trades=sum(1 for fill in realized_fills if fill.realized_pnl < 0),
            approximations=approximations,
        )

    def _manifest(self, summary: BacktestSummary, candles: list[Candle]) -> dict[str, object]:
        simulation_hash = stable_hash(
            {
                "config": self.config.model_dump(mode="json", exclude_none=True),
                "orders": [order.model_dump(mode="json") for order in self.orders],
                "fills": [fill.model_dump(mode="json") for fill in self.fills],
                "ledger": [entry.model_dump(mode="json") for entry in self.ledger],
            }
        )
        config_hash = stable_hash(self.config.model_dump(mode="json", exclude_none=True))
        dataset_hash = stable_hash([candle.model_dump(mode="json") for candle in candles])
        return {
            "run_id": summary.run_id,
            "run_name": summary.run_name,
            "schema_version": 2,
            "hash_schema_version": 1,
            "fidelity": "bar",
            "simulation_hash": simulation_hash,
            "config_hash": config_hash,
            "dataset_hash": dataset_hash,
            "approximations": summary.approximations,
            "engine": "hyperliquid_backtest.engine.backtest.BacktestEngine",
            "provenance": {
                "engine_module": "hyperliquid_backtest.engine.backtest",
                "engine_class": "BacktestEngine",
                "artifacts": {
                    "config": "config.yaml",
                    "candles": "candles.parquet",
                    "funding": "funding.parquet",
                },
            },
        }

    def _max_drawdown(self) -> Decimal:
        peak: Decimal | None = None
        max_dd = Decimal("0")
        for point in self.equity_curve:
            if peak is None or point.equity > peak:
                peak = point.equity
            if peak and peak > 0:
                max_dd = max(max_dd, (peak - point.equity) / peak)
        return max_dd

    def _next_id(self, prefix: str) -> str:
        if prefix == "ord":
            self._order_seq += 1
            return f"ord_{self._order_seq:08d}"
        if prefix == "fill":
            self._fill_seq += 1
            return f"fill_{self._fill_seq:08d}"
        if prefix == "led":
            self._ledger_seq += 1
            return f"led_{self._ledger_seq:08d}"
        count = self._order_seq + self._fill_seq + self._ledger_seq + 1
        return f"{prefix}_{count:08d}"


def _instrument_from_id(instrument_id: str) -> Instrument:
    native_market_id = instrument_id.split(":")[-1]
    return Instrument.from_symbol(native_market_id)


def _scaled_sizing(sizing, ratio: Decimal) -> SizingSpec:
    return SizingSpec(mode=sizing.mode, value=sizing.value * abs(ratio), risk_pct=sizing.risk_pct)

from __future__ import annotations

from decimal import Decimal

from hyperliquid_backtest.domain.instruments import Instrument
from hyperliquid_backtest.domain.market_events import FundingRate
from hyperliquid_backtest.domain.orders import ExitPlan, LiquidityRole, SizingSpec
from hyperliquid_backtest.domain.portfolio import Portfolio, Position
from hyperliquid_backtest.engine.fees import StaticFeeModel
from hyperliquid_backtest.engine.funding import HourlyFundingModel
from hyperliquid_backtest.engine.sizing import PositionSizer


def test_static_fee_cashflow_is_signed_charge() -> None:
    model = StaticFeeModel(maker_fee_bps=Decimal("1.5"), taker_fee_bps=Decimal("4.5"))

    cashflow = model.cashflow_for(Decimal("100"), Decimal("2"), LiquidityRole.TAKER)

    assert cashflow == Decimal("-0.090")


def test_hourly_funding_uses_signed_position_and_oracle() -> None:
    position = Position(
        instrument_id="hyperliquid:mainnet:perp:default:BTC",
        quantity=Decimal("2"),
        average_entry_price=Decimal("100"),
    )
    rate = FundingRate(
        instrument_id=position.instrument_id,
        timestamp=1,
        rate=Decimal("0.0001"),
        oracle_price=Decimal("110"),
    )

    cashflow = HourlyFundingModel().cashflow(position, rate, Decimal("100"))

    assert cashflow == Decimal("-0.0220")


def test_fixed_notional_sizing_converts_usdc_to_base_quantity() -> None:
    instrument = Instrument.from_symbol("BTC", size_decimals=5)
    portfolio = Portfolio.with_balance(Decimal("10000"))

    result = PositionSizer().size(
        SizingSpec(mode="fixed_notional", value=Decimal("1000")),
        instrument=instrument,
        price=Decimal("42000"),
        portfolio=portfolio,
        marks={instrument.instrument_id: Decimal("42000")},
        leverage=3,
    )

    assert result.accepted
    assert result.quantity == Decimal("0.02380")


def test_risk_sizing_uses_stop_distance() -> None:
    instrument = Instrument.from_symbol("BTC", size_decimals=4)
    portfolio = Portfolio.with_balance(Decimal("10000"))

    result = PositionSizer().size(
        SizingSpec(mode="risk", value=Decimal("100")),
        instrument=instrument,
        price=Decimal("100"),
        portfolio=portfolio,
        marks={instrument.instrument_id: Decimal("100")},
        leverage=1,
        exit_plan=ExitPlan(stop_loss_pct=Decimal("0.02")),
    )

    assert result.accepted
    assert result.quantity == Decimal("50.0000")

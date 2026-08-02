from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from hyperliquid_backtest.application.backtests import BacktestService
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.domain.common import utc_ms
from hyperliquid_backtest.domain.market_events import BarInterval, Candle
from hyperliquid_backtest.domain.orders import ExitReason
from hyperliquid_backtest.engine.backtest import BacktestEngine


def make_config(tmp_path: Path, **overrides) -> BacktestConfig:
    payload = {
        "version": 1,
        "run_name": "test",
        "data": {
            "mode": "synthetic",
            "instruments": ["hyperliquid:mainnet:perp:default:BTC"],
            "interval": "1m",
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-01-01T00:05:00Z",
            "synthetic": {"start_price": "100", "bars": 5, "step": "10"},
        },
        "account": {"initial_balance": "10000", "account_mode": "standard", "margin_mode": "cross", "leverage": 2},
        "strategy": {"name": "buy_and_hold", "params": {"side": "long"}},
        "sizing": {"mode": "fixed_notional", "value": "1000"},
        "execution": {
            "order_type": "market",
            "fill_timing": "next_bar_open",
            "intrabar_policy": "pessimistic",
            "slippage_bps": "0",
            "end_of_run": "force_close",
        },
        "costs": {"maker_fee_bps": "1.5", "taker_fee_bps": "4.5", "funding": True},
        "risk": {"take_profit_pct": None, "stop_loss_pct": None},
        "outputs": {"root": str(tmp_path), "formats": ["jsonl"]},
    }
    for key, value in overrides.items():
        payload[key] = value
    return BacktestConfig.model_validate(payload)


def test_service_runs_and_persists_artifacts(tmp_path: Path) -> None:
    config = make_config(tmp_path)

    result = BacktestService(tmp_path).run(config)
    persisted = BacktestService(tmp_path).get(result.run_id)

    assert result.summary.trades == 2
    assert persisted.summary["run_id"] == result.run_id
    assert (tmp_path / "runs" / result.run_id / "fills.jsonl").exists()
    assert result.manifest["simulation_hash"]


def test_run_is_deterministic_for_same_inputs(tmp_path: Path) -> None:
    config = make_config(tmp_path)

    first = BacktestService(tmp_path).run(config)
    second = BacktestService(tmp_path).run(config)

    assert first.run_id == second.run_id
    assert first.manifest["simulation_hash"] == second.manifest["simulation_hash"]


def test_take_profit_exit_on_bar_touch(tmp_path: Path) -> None:
    config = make_config(
        tmp_path,
        risk={"take_profit_pct": "0.05", "stop_loss_pct": None, "liquidation": True},
    )

    result = BacktestService(tmp_path).run(config)

    assert any(fill.reason == ExitReason.TAKE_PROFIT.value for fill in result.fills)


def test_stop_loss_exit_on_bar_touch(tmp_path: Path) -> None:
    data = {
        "mode": "synthetic",
        "instruments": ["hyperliquid:mainnet:perp:default:BTC"],
        "interval": "1m",
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-01-01T00:05:00Z",
        "synthetic": {"start_price": "100", "bars": 5, "step": "-10"},
    }
    config = make_config(
        tmp_path,
        data=data,
        risk={"take_profit_pct": None, "stop_loss_pct": "0.02", "liquidation": True},
    )

    result = BacktestService(tmp_path).run(config)

    assert any(fill.reason == ExitReason.STOP_LOSS.value for fill in result.fills)


def test_pair_strategy_executes_two_legs(tmp_path: Path) -> None:
    first = "hyperliquid:mainnet:perp:default:BTC"
    second = "hyperliquid:mainnet:perp:default:ETH"
    config = BacktestConfig.model_validate(
        {
            "version": 1,
            "run_name": "pair",
            "data": {
                "mode": "synthetic",
                "instruments": [first, second],
                "interval": "1m",
                "start": "2026-01-01T00:00:00Z",
                "end": "2026-01-01T00:04:00Z",
                "synthetic": {"start_price": "100", "bars": 4, "step": "0"},
            },
            "account": {"initial_balance": "10000", "account_mode": "standard", "margin_mode": "cross", "leverage": 2},
            "strategy": {
                "name": "pair_zscore",
                "params": {"first": first, "second": second, "window": 2, "entry_z": "0.5", "exit_z": "0.1"},
            },
            "sizing": {"mode": "fixed_notional", "value": "1000"},
            "execution": {"slippage_bps": "0", "end_of_run": "force_close"},
            "costs": {"maker_fee_bps": "1.5", "taker_fee_bps": "4.5", "funding": False},
            "outputs": {"root": str(tmp_path), "formats": ["jsonl"]},
        }
    )
    start = datetime(2026, 1, 1, tzinfo=UTC)
    candles = []
    first_prices = [Decimal("100"), Decimal("100"), Decimal("120"), Decimal("100")]
    second_prices = [Decimal("100"), Decimal("100"), Decimal("100"), Decimal("100")]
    for index, (first_price, second_price) in enumerate(zip(first_prices, second_prices, strict=True)):
        for instrument_id, price in ((first, first_price), (second, second_price)):
            open_time = start + timedelta(minutes=index)
            candles.append(
                Candle(
                    instrument_id=instrument_id,
                    interval=BarInterval.M1,
                    open_time=utc_ms(open_time),
                    close_time=utc_ms(open_time + timedelta(minutes=1)),
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=Decimal("1"),
                )
            )

    result = BacktestEngine(config).run(candles, [])

    grouped = [order for order in result.orders if order.group_id is not None]
    assert len(grouped) >= 2
    assert {order.instrument_id for order in grouped} == {first, second}

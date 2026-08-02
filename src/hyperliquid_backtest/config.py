from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, field_validator, model_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal, to_utc_datetime, utc_ms
from hyperliquid_backtest.domain.instruments import AccountMode, MarginMode
from hyperliquid_backtest.domain.market_events import BarInterval


class SyntheticDataConfig(StrictBaseModel):
    start_price: Decimal
    bars: int = Field(default=100, ge=1)
    step: Decimal = Decimal("0")

    @field_validator("start_price", "step", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)


class DataConfig(StrictBaseModel):
    mode: Literal["synthetic", "csv", "jsonl", "hyperliquid"] = "synthetic"
    instruments: list[str] = Field(min_length=1)
    interval: BarInterval = BarInterval.M1
    start: datetime
    end: datetime
    candles_path: Path | None = None
    funding_path: Path | None = None
    synthetic: SyntheticDataConfig | None = None
    strict: bool = False

    @field_validator("start", "end", mode="before")
    @classmethod
    def _parse_datetime(cls, value: Any) -> datetime:
        return to_utc_datetime(value)

    @model_validator(mode="after")
    def _validate_range(self) -> "DataConfig":
        if self.end <= self.start:
            raise ValueError("data.end must be after data.start")
        if self.mode in {"csv", "jsonl"} and self.candles_path is None:
            raise ValueError("candles_path is required for csv/jsonl data modes")
        if self.mode == "synthetic" and self.synthetic is None:
            self.synthetic = SyntheticDataConfig(start_price=Decimal("100"), bars=100)
        return self

    @property
    def start_ms(self) -> int:
        return utc_ms(self.start)

    @property
    def end_ms(self) -> int:
        return utc_ms(self.end)


class AccountConfig(StrictBaseModel):
    initial_balance: Decimal
    account_mode: AccountMode = AccountMode.STANDARD
    margin_mode: MarginMode = MarginMode.CROSS
    leverage: int = Field(default=1, ge=1)

    @field_validator("initial_balance", mode="before")
    @classmethod
    def _parse_balance(cls, value: Any) -> Decimal:
        parsed = parse_decimal(value, "initial_balance")
        if parsed <= 0:
            raise ValueError("initial_balance must be positive")
        return parsed


class StrategyConfig(StrictBaseModel):
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class SizingConfig(StrictBaseModel):
    mode: str = "fixed_notional"
    value: Decimal = Decimal("100")
    risk_pct: Decimal | None = None

    @field_validator("value", "risk_pct", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal | None:
        if value is None:
            return None
        return parse_decimal(value)


class ExecutionConfig(StrictBaseModel):
    order_type: Literal["market", "limit"] = "market"
    fill_timing: Literal["next_bar_open", "same_bar_close"] = "next_bar_open"
    intrabar_policy: Literal["pessimistic", "optimistic", "nearest", "reject"] = "pessimistic"
    slippage_bps: Decimal = Decimal("0")
    end_of_run: Literal["mark_to_market", "force_close"] = "force_close"
    allow_partial_fills: bool = False

    @field_validator("slippage_bps", mode="before")
    @classmethod
    def _parse_slippage(cls, value: Any) -> Decimal:
        parsed = parse_decimal(value, "slippage_bps")
        if parsed < 0:
            raise ValueError("slippage_bps cannot be negative")
        return parsed


class CostConfig(StrictBaseModel):
    maker_fee_bps: Decimal = Decimal("1.5")
    taker_fee_bps: Decimal = Decimal("4.5")
    funding: bool = True

    @field_validator("maker_fee_bps", "taker_fee_bps", mode="before")
    @classmethod
    def _parse_fee(cls, value: Any) -> Decimal:
        return parse_decimal(value)


class RiskConfig(StrictBaseModel):
    take_profit_pct: Decimal | None = None
    stop_loss_pct: Decimal | None = None
    trailing_stop_pct: Decimal | None = None
    liquidation: bool = True

    @field_validator("take_profit_pct", "stop_loss_pct", "trailing_stop_pct", mode="before")
    @classmethod
    def _parse_optional_decimal(cls, value: Any) -> Decimal | None:
        if value in (None, ""):
            return None
        parsed = parse_decimal(value)
        if parsed <= 0:
            raise ValueError("risk percentages must be positive")
        return parsed


class OutputConfig(StrictBaseModel):
    root: Path = Path("var")
    formats: list[Literal["jsonl", "csv"]] = Field(default_factory=lambda: ["jsonl"])


class BacktestConfig(StrictBaseModel):
    version: int = 1
    run_name: str = "backtest"
    data: DataConfig
    account: AccountConfig
    strategy: StrategyConfig
    sizing: SizingConfig = Field(default_factory=SizingConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    costs: CostConfig = Field(default_factory=CostConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    outputs: OutputConfig = Field(default_factory=OutputConfig)
    seed: int = 1

    @classmethod
    def from_yaml(cls, path: str | Path) -> "BacktestConfig":
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        return cls.model_validate(payload)

    @classmethod
    def from_json(cls, path: str | Path) -> "BacktestConfig":
        with Path(path).open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return cls.model_validate(payload)

    def to_canonical_json(self) -> str:
        return self.model_dump_json(exclude_none=True, by_alias=True, round_trip=True)

    def runtime_root(self) -> Path:
        return self.outputs.root

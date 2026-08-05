from __future__ import annotations

import hashlib
import inspect
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal


class BuyAndHoldParams(StrictBaseModel):
    side: Literal["long", "short"] = "long"
    instrument_id: str | None = None
    hold_bars: int | None = Field(default=None, ge=1)


class MovingAverageCrossParams(StrictBaseModel):
    instrument_id: str | None = None
    fast: int = Field(default=5, ge=1)
    slow: int = Field(default=20, ge=2)
    side: Literal["long", "short"] = "long"

    @model_validator(mode="after")
    def _validate_windows(self) -> MovingAverageCrossParams:
        if self.fast >= self.slow:
            raise ValueError("fast must be smaller than slow")
        return self


class PairZScoreParams(StrictBaseModel):
    first: str
    second: str
    beta: Decimal = Decimal("1")
    window: int = Field(default=30, ge=2)
    entry_z: Decimal = Decimal("2")
    exit_z: Decimal = Decimal("0.5")

    @field_validator("beta", "entry_z", "exit_z", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

    @model_validator(mode="after")
    def _validate_pair(self) -> PairZScoreParams:
        if self.first == self.second:
            raise ValueError("first and second instruments must differ")
        return self


class NumeraiCryptoWeeklyTopParams(StrictBaseModel):
    signal_path: str
    first_entry_date: str
    signal_lag_days: int = Field(default=1, ge=1)
    entry_schedule: Literal["every_7_calendar_days"] = "every_7_calendar_days"
    entry_side: Literal["long"] = "long"
    allow_overlapping_positions: bool = True
    entry_sizing: Literal["use_config"] = "use_config"
    max_hold_days: int = Field(default=28, ge=1)
    exit_evaluation: Literal["daily_close"] = "daily_close"
    signal_date_column: str = "date"
    signal_symbol_column: str = "symbol"
    signal_value_column: str = "prediction"
    selected_instruments_by_entry_date: dict[str, str] | None = Field(
        default=None,
        json_schema_extra={"ui_hidden": True},
    )
    selection_records: list[dict[str, Any]] | None = Field(
        default=None,
        json_schema_extra={"ui_hidden": True},
    )
    resolved_instrument_metadata: dict[str, dict[str, Any]] | None = Field(
        default=None,
        json_schema_extra={"ui_hidden": True},
    )


class StrategyDefinition(StrictBaseModel):
    name: str
    display_name: str
    description: str
    documentation: str
    factory_path: str
    module_path: str
    parameter_model: str
    parameter_schema: dict[str, Any]
    source_file: str | None = None
    source_file_sha256: str | None = None
    git_revision: str | None = None
    git_dirty: bool
    ui_supported: bool = True


PARAMETER_MODELS: dict[str, type[StrictBaseModel]] = {
    "buy_and_hold": BuyAndHoldParams,
    "moving_average_cross": MovingAverageCrossParams,
    "pair_zscore": PairZScoreParams,
    "numerai_crypto_weekly_top": NumeraiCryptoWeeklyTopParams,
}


def strategy_definition(
    *,
    name: str,
    display_name: str,
    description: str,
    documentation: str,
    factory: Any,
    parameter_model: type[StrictBaseModel],
    ui_supported: bool = True,
) -> StrategyDefinition:
    source_file = _source_file(factory)
    git_revision, git_dirty = _git_state(source_file)
    return StrategyDefinition(
        name=name,
        display_name=display_name,
        description=description,
        documentation=documentation,
        factory_path=f"{factory.__module__}.{factory.__qualname__}",
        module_path=factory.__module__,
        parameter_model=f"{parameter_model.__module__}.{parameter_model.__qualname__}",
        parameter_schema=parameter_model.model_json_schema(),
        source_file=str(source_file) if source_file else None,
        source_file_sha256=_sha256_file(source_file) if source_file else None,
        git_revision=git_revision,
        git_dirty=git_dirty,
        ui_supported=ui_supported,
    )


def _source_file(factory: Any) -> Path | None:
    raw = inspect.getsourcefile(factory)
    return Path(raw).resolve() if raw else None


def _sha256_file(path: Path | None) -> str | None:
    if path is None or not path.exists():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_state(path: Path | None) -> tuple[str | None, bool]:
    if path is None:
        return None, False
    repo = _find_repo(path)
    if repo is None:
        return None, False
    revision = _git(repo, "rev-parse", "HEAD")
    status = _git(repo, "status", "--porcelain")
    return revision, bool(status)


def _find_repo(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo,
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()

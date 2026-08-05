from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, field_validator

from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.domain.common import StrictBaseModel, parse_decimal


class UiRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    DELETED = "deleted"


TERMINAL_STATUSES = {
    UiRunStatus.COMPLETED.value,
    UiRunStatus.COMPLETED_WITH_WARNINGS.value,
    UiRunStatus.FAILED.value,
    UiRunStatus.INTERRUPTED.value,
}

ACTIVE_STATUSES = {UiRunStatus.QUEUED.value, UiRunStatus.RUNNING.value}


class RunDraft(StrictBaseModel):
    name: str = Field(min_length=1, max_length=160)
    prompt: str | None = None
    strategy_notes: str | None = None
    benchmarks: list[Literal["BTC", "ETH"]] = Field(default_factory=lambda: ["BTC", "ETH"])
    config: BacktestConfig


class ValidationResponse(StrictBaseModel):
    ok: bool
    canonical_yaml: str
    display_command: str
    prompt: str
    prompt_source: Literal["user", "generated"]
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class RunCreateResponse(StrictBaseModel):
    execution_id: str
    status: UiRunStatus
    canonical_yaml_sha256: str
    display_command: str


class DeleteIntentResponse(StrictBaseModel):
    execution_id: str
    token: str
    expires_at_ms: int


class DeleteRunRequest(StrictBaseModel):
    token: str
    # Kept as an optional compatibility field for older API clients. The UI
    # no longer asks users to type the run name; the one-use delete token is
    # the confirmation proof.
    name: str | None = None


class LegacyImportRequest(StrictBaseModel):
    source_keys: list[str] | None = Field(default=None, max_length=100)
    engine_run_ids: list[str] | None = Field(default=None, max_length=100)
    folder: str | None = Field(default=None, max_length=500)


class CommentRequest(StrictBaseModel):
    body: str = Field(max_length=20000)


class ChartPoint(StrictBaseModel):
    timestamp: int
    value: str | int | None


class ChartSeries(StrictBaseModel):
    id: str
    label: str
    unit: str
    render: Literal["line", "step-end"] = "line"
    carry_forward: bool = False
    downsampled: bool = False
    points: list[ChartPoint]


class ChartResponse(StrictBaseModel):
    execution_id: str
    start_ms: int | None
    end_ms: int | None
    timezone: Literal["UTC"] = "UTC"
    max_points: int
    series: list[ChartSeries]


class SeriesUploadResponse(StrictBaseModel):
    series_id: str
    checksum: str
    columns: list[str]
    rows: int
    validation_report: dict[str, Any]


class ApiError(StrictBaseModel):
    code: str
    message: str
    field_errors: dict[str, str] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)


class DecimalString(StrictBaseModel):
    value: Decimal

    @field_validator("value", mode="before")
    @classmethod
    def _parse_decimal(cls, value: Any) -> Decimal:
        return parse_decimal(value)

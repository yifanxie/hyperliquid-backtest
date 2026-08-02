from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from typing import Any

from pydantic import BaseModel, ConfigDict


DECIMAL_ZERO = Decimal("0")
DECIMAL_ONE = Decimal("1")
BPS_DENOMINATOR = Decimal("10000")


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=False,
        populate_by_name=True,
        validate_assignment=True,
        arbitrary_types_allowed=True,
    )


def parse_decimal(value: Any, field_name: str = "value") -> Decimal:
    if isinstance(value, Decimal):
        parsed = value
    else:
        try:
            parsed = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"{field_name} must be decimal-like") from exc
    if not parsed.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return parsed


def require_positive(value: Decimal, field_name: str = "value") -> Decimal:
    if value <= DECIMAL_ZERO:
        raise ValueError(f"{field_name} must be positive")
    return value


def quantize_down(value: Decimal, decimals: int) -> Decimal:
    quantum = Decimal(1).scaleb(-decimals)
    return value.quantize(quantum, rounding=ROUND_DOWN)


def quantize_half_up(value: Decimal, decimals: int) -> Decimal:
    quantum = Decimal(1).scaleb(-decimals)
    return value.quantize(quantum, rounding=ROUND_HALF_UP)


def to_utc_datetime(value: datetime | str | int | float) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        raw = float(value)
        dt = datetime.fromtimestamp(raw / 1000 if raw > 10_000_000_000 else raw, tz=UTC)
    elif isinstance(value, str):
        normalized = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
    else:
        raise ValueError("timestamp must be datetime, ISO string, or epoch")
    if dt.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return dt.astimezone(UTC)


def utc_ms(value: datetime | str | int | float) -> int:
    return int(to_utc_datetime(value).timestamp() * 1000)


def ms_to_datetime(value: int) -> datetime:
    return datetime.fromtimestamp(value / 1000, tz=UTC)


def bps_to_rate(bps: Decimal) -> Decimal:
    return bps / BPS_DENOMINATOR


def decimal_to_str(value: Decimal) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        return format(normalized, "f")
    return format(normalized, "f")

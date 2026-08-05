from __future__ import annotations

import csv
import hashlib
import io
import shutil
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from hyperliquid_backtest.data.storage import write_parquet
from hyperliquid_backtest.domain.common import to_utc_datetime
from hyperliquid_backtest_ui.db import UiDatabase
from hyperliquid_backtest_ui.models import SeriesUploadResponse

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_ROWS = 1_000_000
MAX_NUMERIC_COLUMNS = 32


def series_template(run: dict[str, Any]) -> str:
    timeline = master_timeline(run)
    handle = io.StringIO()
    writer = csv.writer(handle)
    writer.writerow(["timestamp", "custom_value"])
    for timestamp in timeline:
        writer.writerow([_iso_ms(timestamp), ""])
    return handle.getvalue()


def master_timeline(run: dict[str, Any]) -> list[int]:
    import pyarrow.parquet as pq

    artifact_root = Path(str(run.get("artifact_root") or ""))
    path = artifact_root / "candles.parquet"
    if not path.exists():
        return []
    rows = pq.read_table(path, columns=["open_time"]).to_pylist()
    return sorted({int(row["open_time"]) for row in rows})


def store_custom_series(
    db: UiDatabase,
    *,
    ui_root: Path,
    run: dict[str, Any],
    body: bytes,
    name: str,
    unit: str,
    now_ms: int,
) -> SeriesUploadResponse:
    if len(body) > MAX_UPLOAD_BYTES:
        raise ValueError("CSV exceeds 50 MiB limit")

    checksum = hashlib.sha256(body).hexdigest()
    text = body.decode("utf-8-sig")
    timeline = master_timeline(run)
    if not timeline:
        raise ValueError("run has no candle timeline for custom series alignment")

    records, columns, report = _parse_csv(text, timeline)
    series_id = uuid.uuid4().hex
    upload_dir = ui_root / "uploads" / checksum
    upload_dir.mkdir(parents=True, exist_ok=True)
    raw_path = upload_dir / "raw.csv"
    if not raw_path.exists():
        raw_path.write_bytes(body)

    execution_dir = ui_root / "runs" / str(run["execution_id"])
    normalized_dir = execution_dir / "series"
    normalized_path = normalized_dir / f"{series_id}.parquet"
    write_parquet(normalized_path, records)

    db.insert_series(
        {
            "series_id": series_id,
            "execution_id": run["execution_id"],
            "name": name,
            "unit": unit,
            "checksum": checksum,
            "raw_path": str(raw_path),
            "normalized_path": str(normalized_path),
            "columns": columns,
            "validation": report,
            "created_at_ms": now_ms,
            "deleted_at_ms": None,
        }
    )
    return SeriesUploadResponse(
        series_id=series_id,
        checksum=checksum,
        columns=columns,
        rows=len(records),
        validation_report=report,
    )


def delete_custom_series(
    db: UiDatabase,
    *,
    ui_root: Path,
    run: dict[str, Any],
    series_id: str,
    now_ms: int,
) -> None:
    record = db.get_series(series_id)
    if (
        record is None
        or record["execution_id"] != run["execution_id"]
        or record.get("deleted_at_ms")
    ):
        raise KeyError("series not found")
    trash_dir = ui_root / "runs" / str(run["execution_id"]) / "trash" / "series" / series_id
    trash_dir.mkdir(parents=True, exist_ok=True)
    for key in ("raw_path", "normalized_path"):
        path = Path(str(record[key]))
        if path.exists():
            target = trash_dir / path.name
            if target.exists():
                target = trash_dir / f"{now_ms}-{path.name}"
            shutil.move(str(path), str(target))
    db.mark_series_deleted(series_id, now_ms)


def _parse_csv(
    text: str, timeline: list[int]
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    header_reader = csv.reader(io.StringIO(text))
    try:
        header = next(header_reader)
    except StopIteration as exc:
        raise ValueError("CSV is empty") from exc
    if len(header) != len(set(header)):
        raise ValueError("CSV contains duplicate headers")
    if "timestamp" not in header:
        raise ValueError("CSV requires a timestamp column")
    columns = [column for column in header if column != "timestamp"]
    if not 1 <= len(columns) <= MAX_NUMERIC_COLUMNS:
        raise ValueError("CSV must contain one to 32 numeric columns")

    timeline_set = set(timeline)
    reader = csv.DictReader(io.StringIO(text))
    timestamp_kind: str | None = None
    previous_timestamp: int | None = None
    records: list[dict[str, Any]] = []
    for index, row in enumerate(reader, start=2):
        if len(records) >= MAX_ROWS:
            raise ValueError("CSV exceeds 1,000,000 row limit")
        timestamp, detected_kind = _parse_timestamp(str(row["timestamp"]).strip())
        timestamp_kind = timestamp_kind or detected_kind
        if detected_kind != timestamp_kind:
            raise ValueError("CSV mixes timestamp formats")
        if timestamp not in timeline_set:
            raise ValueError(f"timestamp at row {index} is not in the run timeline")
        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise ValueError("timestamps must be ordered and unique")
        previous_timestamp = timestamp
        output: dict[str, Any] = {"timestamp": timestamp}
        for column in columns:
            raw_value = str(row[column]).strip()
            if raw_value == "":
                output[column] = None
                continue
            output[column] = _parse_decimal(raw_value, index, column)
        records.append(output)

    if not records:
        raise ValueError("CSV contains no data rows")
    if records[0]["timestamp"] != timeline[0] or records[-1]["timestamp"] != timeline[-1]:
        raise ValueError("CSV must include the first and last timestamps from the run timeline")
    _validate_decimal128(records, columns)
    return (
        records,
        columns,
        {
            "rows": len(records),
            "timestamp_format": timestamp_kind,
            "gaps": len(timeline) - len(records),
            "columns": columns,
        },
    )


def _parse_timestamp(value: str) -> tuple[int, str]:
    if value.isdigit():
        timestamp = int(value)
        if timestamp < 1_000_000_000_000 or timestamp > 10_000_000_000_000:
            raise ValueError("epoch timestamps must be milliseconds")
        return timestamp, "epoch_ms"
    return int(to_utc_datetime(value).timestamp() * 1000), "iso8601"


def _parse_decimal(value: str, row: int, column: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid numeric value at row {row}, column {column}") from exc
    if not parsed.is_finite():
        raise ValueError(f"non-finite numeric value at row {row}, column {column}")
    return parsed


def _validate_decimal128(records: list[dict[str, Any]], columns: list[str]) -> None:
    for column in columns:
        for row in records:
            value = row.get(column)
            if value is None:
                continue
            scale = max(-value.as_tuple().exponent, 0)
            integer_digits = max(value.adjusted() + 1, 1) if value != 0 else 1
            if integer_digits + scale > 38:
                raise ValueError(f"column {column} exceeds Decimal128 precision")


def _iso_ms(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp / 1000, tz=UTC).isoformat().replace("+00:00", "Z")

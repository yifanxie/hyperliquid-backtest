from __future__ import annotations

import bisect
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from hyperliquid_backtest_ui.db import UiDatabase
from hyperliquid_backtest_ui.models import ChartResponse, ChartSeries


def build_chart(db: UiDatabase, run: dict[str, Any], max_points: int = 10_000) -> ChartResponse:
    artifact_root = Path(str(run.get("artifact_root") or ""))
    candles = _read_parquet_records(artifact_root / "candles.parquet")
    timeline = sorted(
        {int(row["open_time"]) for row in candles if row.get("open_time") is not None}
    )
    if not timeline:
        return ChartResponse(
            execution_id=run["execution_id"],
            start_ms=None,
            end_ms=None,
            max_points=max_points,
            series=[],
        )

    summary = run.get("summary") or {}
    config = run.get("config") or {}
    initial_balance = _decimal(
        summary.get("initial_balance") or config.get("account", {}).get("initial_balance") or "0"
    )

    equity = _read_jsonl(artifact_root / "equity.jsonl")
    fills = _read_jsonl(artifact_root / "fills.jsonl")

    series = [
        _equity_series(
            "net_pnl_usdc",
            "Cumulative net P/L",
            "USDC",
            timeline,
            equity,
            initial_balance,
            percent=False,
            max_points=max_points,
        ),
        _equity_series(
            "net_pnl_pct",
            "Cumulative net P/L %",
            "%",
            timeline,
            equity,
            initial_balance,
            percent=True,
            max_points=max_points,
        ),
        _fill_count_series(
            "winning_realized_fills",
            "Cumulative wins",
            timeline,
            fills,
            winning=True,
            max_points=max_points,
        ),
        _fill_count_series(
            "losing_realized_fills",
            "Cumulative losses",
            timeline,
            fills,
            winning=False,
            max_points=max_points,
        ),
        _benchmark_series("btc_close", "BTC close", "USDC", "BTC", timeline, candles, max_points),
        _benchmark_series("eth_close", "ETH close", "USDC", "ETH", timeline, candles, max_points),
    ]
    series.extend(_custom_series(db, run["execution_id"], timeline, max_points))
    return ChartResponse(
        execution_id=run["execution_id"],
        start_ms=timeline[0],
        end_ms=timeline[-1],
        max_points=max_points,
        series=series,
    )


def _equity_series(
    series_id: str,
    label: str,
    unit: str,
    timeline: list[int],
    rows: list[dict[str, Any]],
    initial_balance: Decimal,
    *,
    percent: bool,
    max_points: int,
) -> ChartSeries:
    by_bar: dict[int, Decimal] = {}
    for row in sorted(rows, key=lambda item: int(item["timestamp"])):
        index = _bar_index(timeline, int(row["timestamp"]))
        if index is not None:
            by_bar[index] = _decimal(row["equity"])
    current = initial_balance
    points = []
    for index, timestamp in enumerate(timeline):
        if index in by_bar:
            current = by_bar[index]
        pnl = current - initial_balance
        value = (
            Decimal("0")
            if not percent
            else (Decimal("0") if initial_balance == 0 else Decimal("100") * pnl / initial_balance)
        )
        if not percent:
            value = pnl
        points.append({"timestamp": timestamp, "value": _decimal_string(value)})
    downsampled = _downsample_decimal(points, max_points)
    return ChartSeries(
        id=series_id,
        label=label,
        unit=unit,
        carry_forward=True,
        downsampled=len(downsampled) != len(points),
        points=downsampled,
    )


def _fill_count_series(
    series_id: str,
    label: str,
    timeline: list[int],
    fills: list[dict[str, Any]],
    *,
    winning: bool,
    max_points: int,
) -> ChartSeries:
    counts_by_bar: dict[int, int] = {}
    count = 0
    for fill in sorted(
        fills, key=lambda item: (int(item["timestamp"]), str(item.get("fill_id", "")))
    ):
        realized = _decimal(fill.get("realized_pnl", "0"))
        if realized == 0:
            continue
        is_win = realized > 0
        if is_win != winning:
            continue
        count += 1
        index = _bar_index(timeline, int(fill["timestamp"]))
        if index is not None:
            counts_by_bar[index] = count
    points = []
    current = 0
    for index, timestamp in enumerate(timeline):
        if index in counts_by_bar:
            current = counts_by_bar[index]
        points.append({"timestamp": timestamp, "value": current})
    downsampled = _downsample_step(points, max_points)
    return ChartSeries(
        id=series_id,
        label=label,
        unit="count",
        render="step-end",
        carry_forward=True,
        downsampled=len(downsampled) != len(points),
        points=downsampled,
    )


def _benchmark_series(
    series_id: str,
    label: str,
    unit: str,
    symbol: str,
    timeline: list[int],
    candles: list[dict[str, Any]],
    max_points: int,
) -> ChartSeries:
    by_time: dict[int, str] = {}
    for candle in candles:
        instrument_id = str(candle.get("instrument_id") or "")
        if instrument_id.split(":")[-1] == symbol:
            by_time[int(candle["open_time"])] = _decimal_string(_decimal(candle["close"]))
    points = [{"timestamp": timestamp, "value": by_time.get(timestamp)} for timestamp in timeline]
    downsampled = _downsample_decimal(points, max_points)
    return ChartSeries(
        id=series_id,
        label=label,
        unit=unit,
        downsampled=len(downsampled) != len(points),
        points=downsampled,
    )


def _custom_series(
    db: UiDatabase,
    execution_id: str,
    timeline: list[int],
    max_points: int,
) -> list[ChartSeries]:
    output: list[ChartSeries] = []
    for record in db.list_series(execution_id):
        rows = _read_parquet_records(Path(str(record["normalized_path"])))
        columns = list(record["columns"])
        for column in columns:
            by_time = {
                int(row["timestamp"]): _decimal_string(_decimal(row[column]))
                for row in rows
                if row.get(column) is not None
            }
            points = [
                {"timestamp": timestamp, "value": by_time.get(timestamp)} for timestamp in timeline
            ]
            downsampled = _downsample_decimal(points, max_points)
            output.append(
                ChartSeries(
                    id=f"{record['series_id']}:{column}",
                    label=f"{record['name']} - {column}",
                    unit=str(record["unit"]),
                    downsampled=len(downsampled) != len(points),
                    points=downsampled,
                )
            )
    return output


def _bar_index(timeline: list[int], timestamp: int) -> int | None:
    index = bisect.bisect_right(timeline, timestamp) - 1
    if index < 0:
        return None
    return index


def _downsample_decimal(points: list[dict[str, Any]], max_points: int) -> list[dict[str, Any]]:
    if len(points) <= max_points:
        return points
    bucket_size = max(1, (len(points) - 2) // max(max_points - 2, 1))
    output = [points[0]]
    index = 1
    while index < len(points) - 1 and len(output) < max_points - 1:
        bucket = points[index : min(index + bucket_size, len(points) - 1)]
        present = [point for point in bucket if point["value"] is not None]
        output.append(present[len(present) // 2] if present else bucket[-1])
        index += bucket_size
    output.append(points[-1])
    return output[:max_points]


def _downsample_step(points: list[dict[str, Any]], max_points: int) -> list[dict[str, Any]]:
    if len(points) <= max_points:
        return points
    bucket_size = max(1, (len(points) - 2) // max(max_points - 2, 1))
    output = [points[0]]
    index = 1
    while index < len(points) - 1 and len(output) < max_points - 1:
        bucket = points[index : min(index + bucket_size, len(points) - 1)]
        output.append(bucket[-1])
        index += bucket_size
    output.append(points[-1])
    return output[:max_points]


def _read_parquet_records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    table = pq.read_table(path)
    return table.to_pylist()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def _decimal(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _decimal_string(value: Decimal) -> str:
    return format(value, "f")

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import Field

from hyperliquid_backtest.application.jobs import BacktestJob, JobStatus
from hyperliquid_backtest.application.market_data import MarketDataService
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.catalog import Catalog
from hyperliquid_backtest.data.quality import inspect_candles
from hyperliquid_backtest.data.storage import (
    RunPaths,
    write_csv,
    write_json,
    write_jsonl,
    write_parquet,
    write_yaml,
)
from hyperliquid_backtest.domain.common import StrictBaseModel
from hyperliquid_backtest.domain.market_events import Candle, FundingRate
from hyperliquid_backtest.engine.backtest import BacktestEngine, BacktestEngineResult
from hyperliquid_backtest.strategies.registry import StrategyRegistry, default_registry


class ValidationReport(StrictBaseModel):
    ok: bool
    config: BacktestConfig
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def raise_for_errors(self) -> None:
        if self.errors:
            raise ValueError("; ".join(self.errors))


class PersistedRun(StrictBaseModel):
    run_id: str
    status: str
    summary: dict[str, Any]
    manifest: dict[str, Any]
    artifacts: dict[str, str]


class BacktestService:
    def __init__(
        self,
        runtime_root: Path,
        *,
        market_data: MarketDataService | None = None,
        catalog: Catalog | None = None,
        registry: StrategyRegistry | None = None,
    ) -> None:
        self.runtime_root = runtime_root
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.market_data = market_data or MarketDataService(runtime_root)
        self.catalog = catalog or Catalog(runtime_root / "catalog.sqlite3")
        self.registry = registry or default_registry()

    def validate(self, config: BacktestConfig) -> ValidationReport:
        return asyncio.run(self.validate_async(config))

    async def validate_async(self, config: BacktestConfig) -> ValidationReport:
        errors: list[str] = []
        warnings: list[str] = []
        if config.account.account_mode.value != "standard":
            errors.append("v1 supports standard account mode only")
        if config.strategy.name not in self.registry.names():
            errors.append(f"unknown strategy '{config.strategy.name}'")
        try:
            candles, _ = await self.market_data.load_for_backtest(config)
            quality = inspect_candles(candles)
            warnings.extend(quality.warnings)
            errors.extend(quality.errors)
            available = {candle.instrument_id for candle in candles}
            missing = set(config.data.instruments) - available
            if missing:
                errors.append(f"missing candles for instruments: {', '.join(sorted(missing))}")
        except Exception as exc:
            errors.append(str(exc))
        return ValidationReport(ok=not errors, config=config, errors=errors, warnings=warnings)

    def submit(self, config: BacktestConfig) -> BacktestJob:
        result = self.run(config)
        return BacktestJob(run_id=result.run_id, status=JobStatus.COMPLETED)

    async def submit_async(self, config: BacktestConfig) -> BacktestJob:
        result = await self.run_async(config)
        return BacktestJob(run_id=result.run_id, status=JobStatus.COMPLETED)

    def run(self, config: BacktestConfig) -> BacktestEngineResult:
        return asyncio.run(self.run_async(config))

    async def run_async(self, config: BacktestConfig) -> BacktestEngineResult:
        created_at_ms = _now_ms()
        candles, funding = await self.market_data.load_for_backtest(config)
        engine = BacktestEngine(config, registry=self.registry)
        result = engine.run(candles, funding)
        self._persist_result(config, result, candles, funding, created_at_ms)
        return result

    def get(self, run_id: str) -> PersistedRun:
        run = self.catalog.get_run(run_id)
        if run is None:
            raise KeyError(f"run not found: {run_id}")
        paths = RunPaths.for_run(Path(run["root"]), run_id)
        summary = _read_json(paths.summary)
        manifest = _read_json(paths.manifest)
        artifacts = {item["name"]: item["path"] for item in self.catalog.list_artifacts(run_id)}
        return PersistedRun(
            run_id=run_id,
            status=run["status"],
            summary=summary,
            manifest=manifest,
            artifacts=artifacts,
        )

    def list(self) -> list[dict[str, Any]]:
        return self.catalog.list_runs()

    def _persist_result(
        self,
        config: BacktestConfig,
        result: BacktestEngineResult,
        candles: list[Candle],
        funding: list[FundingRate],
        created_at_ms: int,
    ) -> None:
        paths = RunPaths.for_run(config.outputs.root, result.run_id)
        write_yaml(paths.config, config.model_dump(mode="json", exclude_none=True))
        write_parquet(paths.candles, candles)
        write_parquet(paths.funding, funding)
        write_json(paths.manifest, result.manifest)
        write_json(paths.summary, result.summary)
        write_jsonl(paths.orders, result.orders)
        write_jsonl(paths.fills, result.fills)
        write_jsonl(paths.ledger, result.ledger)
        write_jsonl(paths.equity, result.equity_curve)
        write_jsonl(paths.logs, result.logs)
        if "csv" in config.outputs.formats:
            write_csv(
                paths.root / "fills.csv", [fill.model_dump(mode="json") for fill in result.fills]
            )
            write_csv(
                paths.root / "ledger.csv",
                [entry.model_dump(mode="json") for entry in result.ledger],
            )
            write_csv(
                paths.root / "equity.csv",
                [point.model_dump(mode="json") for point in result.equity_curve],
            )
        self.catalog.upsert_run(
            run_id=result.run_id,
            run_name=config.run_name,
            status=JobStatus.COMPLETED.value,
            created_at_ms=created_at_ms,
            completed_at_ms=_now_ms(),
            root=str(config.outputs.root),
            config_hash=result.manifest["config_hash"],
            simulation_hash=result.manifest["simulation_hash"],
        )
        for name, path in {
            "config.yaml": paths.config,
            "candles.parquet": paths.candles,
            "funding.parquet": paths.funding,
            "manifest.json": paths.manifest,
            "summary.json": paths.summary,
            "orders.jsonl": paths.orders,
            "fills.jsonl": paths.fills,
            "ledger.jsonl": paths.ledger,
            "equity.jsonl": paths.equity,
            "run.log.jsonl": paths.logs,
        }.items():
            self.catalog.add_artifact(result.run_id, name, path, _content_type(name))
        if "csv" in config.outputs.formats:
            for name in ("fills.csv", "ledger.csv", "equity.csv"):
                self.catalog.add_artifact(result.run_id, name, paths.root / name, "text/csv")


def _now_ms() -> int:
    return int(datetime.now(tz=UTC).timestamp() * 1000)


def _read_json(path: Path) -> dict[str, Any]:
    import json

    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _content_type(name: str) -> str:
    if name.endswith(".json"):
        return "application/json"
    if name.endswith(".jsonl"):
        return "application/x-ndjson"
    if name.endswith(".csv"):
        return "text/csv"
    return "application/octet-stream"

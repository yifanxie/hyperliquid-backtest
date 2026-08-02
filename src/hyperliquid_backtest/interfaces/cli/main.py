from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from hyperliquid_backtest.adapters.hyperliquid.rest import HyperliquidInfoClient
from hyperliquid_backtest.bootstrap import Toolkit
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.normalize import load_candles_csv, load_candles_jsonl
from hyperliquid_backtest.data.quality import inspect_candles
from hyperliquid_backtest.strategies.registry import default_registry


app = typer.Typer(help="Hyperliquid backtesting toolkit.")
data_app = typer.Typer(help="Market-data commands.")
backtest_app = typer.Typer(help="Backtest commands.")
strategy_app = typer.Typer(help="Strategy commands.")
instrument_app = typer.Typer(help="Instrument commands.")
api_app = typer.Typer(help="Local API commands.")

app.add_typer(data_app, name="data")
app.add_typer(backtest_app, name="backtest")
app.add_typer(strategy_app, name="strategy")
app.add_typer(instrument_app, name="instruments")
app.add_typer(api_app, name="api")

console = Console()


@app.command()
def doctor() -> None:
    """Check runtime and optional interfaces."""
    import sys

    table = Table("Check", "Status")
    table.add_row("python", sys.version.split()[0])
    for module in ("pydantic", "typer", "fastapi", "httpx", "websockets", "yaml"):
        try:
            __import__(module)
            table.add_row(module, "ok")
        except Exception as exc:
            table.add_row(module, f"missing: {exc}")
    console.print(table)


@strategy_app.command("list")
def strategy_list() -> None:
    """List installed/allowlisted strategies."""
    table = Table("Strategy")
    for name in default_registry().names():
        table.add_row(name)
    console.print(table)


@data_app.command("inspect")
def data_inspect(
    path: Annotated[Path, typer.Argument(help="CSV or JSONL candle file.")],
    fmt: Annotated[str, typer.Option("--format", "-f")] = "csv",
) -> None:
    """Inspect local candle data for duplicates and gaps."""
    candles = load_candles_jsonl(path) if fmt == "jsonl" else load_candles_csv(path)
    report = inspect_candles(candles)
    console.print_json(data={
        "ok": report.ok,
        "rows": report.row_count,
        "duplicates": report.duplicate_count,
        "gaps": report.gap_count,
        "errors": report.errors,
        "warnings": report.warnings,
    })


@data_app.command("fetch-candles")
def data_fetch_candles(
    coin: Annotated[str, typer.Argument(help="Hyperliquid coin symbol, e.g. BTC.")],
    start: Annotated[str, typer.Option("--start")],
    end: Annotated[str, typer.Option("--end")],
    interval: Annotated[str, typer.Option("--interval")] = "1m",
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
) -> None:
    """Fetch recent public Hyperliquid candles through the Info API."""
    from hyperliquid_backtest.adapters.hyperliquid.identifiers import perp_instrument_id
    from hyperliquid_backtest.domain.common import to_utc_datetime
    from hyperliquid_backtest.domain.market_events import BarInterval

    async def _run() -> list[dict[str, object]]:
        client = HyperliquidInfoClient()
        rows = []
        async for candle in client.fetch_candles(
            perp_instrument_id(coin),
            BarInterval(interval),
            to_utc_datetime(start),
            to_utc_datetime(end),
        ):
            rows.append(candle.model_dump(mode="json"))
        return rows

    rows = asyncio.run(_run())
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True))
                handle.write("\n")
    console.print_json(data={"rows": len(rows), "output": str(output) if output else None})


@instrument_app.command("list")
def instrument_list(
    network: Annotated[str, typer.Option("--network")] = "mainnet",
    limit: Annotated[int, typer.Option("--limit")] = 25,
) -> None:
    """List current public Hyperliquid perp instruments."""

    async def _run():
        return await HyperliquidInfoClient(network=network).instruments()

    instruments = asyncio.run(_run())
    table = Table("Instrument ID", "Coin", "Size Decimals", "Max Leverage", "Active")
    for instrument in instruments[:limit]:
        table.add_row(
            instrument.instrument_id,
            instrument.coin,
            str(instrument.size_decimals),
            str(instrument.max_leverage),
            str(instrument.active),
        )
    console.print(table)


@backtest_app.command("validate")
def backtest_validate(
    config_path: Annotated[Path, typer.Argument(help="Backtest YAML config.")],
    var_root: Annotated[Path, typer.Option("--var-root")] = Path("var"),
) -> None:
    """Validate a backtest config and data coverage."""
    config = BacktestConfig.from_yaml(config_path)
    report = Toolkit.open_local(var_root).backtests.validate(config)
    console.print_json(data=report.model_dump(mode="json"))
    raise typer.Exit(0 if report.ok else 2)


@backtest_app.command("run")
def backtest_run(
    config_path: Annotated[Path, typer.Argument(help="Backtest YAML config.")],
    var_root: Annotated[Path, typer.Option("--var-root")] = Path("var"),
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Run a backtest and persist artifacts."""
    config = BacktestConfig.from_yaml(config_path)
    result = Toolkit.open_local(var_root).backtests.run(config)
    if json_output:
        console.print_json(data=result.summary.model_dump(mode="json"))
        return
    table = Table("Metric", "Value")
    summary = result.summary
    for key in (
        "run_id",
        "final_equity",
        "net_pnl",
        "net_return",
        "max_drawdown",
        "total_fees",
        "total_funding",
        "trades",
    ):
        table.add_row(key, str(getattr(summary, key)))
    console.print(table)
    console.print(f"Artifacts: {config.outputs.root / 'runs' / result.run_id}")


@backtest_app.command("list")
def backtest_list(var_root: Annotated[Path, typer.Option("--var-root")] = Path("var")) -> None:
    """List recent persisted runs."""
    runs = Toolkit.open_local(var_root).backtests.list()
    table = Table("Run ID", "Name", "Status", "Completed")
    for run in runs:
        table.add_row(run["run_id"], run["run_name"], run["status"], str(run["completed_at_ms"]))
    console.print(table)


@backtest_app.command("show")
def backtest_show(
    run_id: Annotated[str, typer.Argument()],
    var_root: Annotated[Path, typer.Option("--var-root")] = Path("var"),
) -> None:
    """Show a persisted run summary."""
    run = Toolkit.open_local(var_root).backtests.get(run_id)
    console.print_json(data=run.model_dump(mode="json"))


@api_app.command("serve")
def api_serve(
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port")] = 8000,
    var_root: Annotated[Path, typer.Option("--var-root")] = Path("var"),
) -> None:
    """Serve the local HTTP API."""
    import uvicorn

    from hyperliquid_backtest.interfaces.api.app import create_app

    uvicorn.run(create_app(var_root), host=host, port=port, log_level="info", reload=False)


if __name__ == "__main__":
    app()

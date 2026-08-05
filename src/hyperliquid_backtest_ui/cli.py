from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

app = typer.Typer(help="Serve the Hyperliquid backtest local UI.")


@app.callback()
def main() -> None:
    """Hyperliquid backtest UI commands."""


@app.command("serve")
def serve(
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port")] = 8765,
    ui_root: Annotated[Path, typer.Option("--ui-root")] = Path("var/ui"),
    core_var_root: Annotated[Path, typer.Option("--core-var-root")] = Path("var"),
    legacy_root: Annotated[Path, typer.Option("--legacy-root")] = Path("backtest_runs"),
    dev_origin: Annotated[str | None, typer.Option("--dev-origin")] = None,
    timeout_seconds: Annotated[int, typer.Option("--timeout-seconds")] = 7200,
) -> None:
    """Serve the UI API and, when built, the React app from ui/dist."""
    import uvicorn

    from hyperliquid_backtest_ui.api import create_app

    uvicorn.run(
        create_app(
            ui_root,
            core_runtime_root=core_var_root,
            legacy_root=legacy_root,
            host=host,
            port=port,
            dev_origin=dev_origin,
            timeout_seconds=timeout_seconds,
        ),
        host=host,
        port=port,
        log_level="info",
        reload=False,
    )


if __name__ == "__main__":
    app()

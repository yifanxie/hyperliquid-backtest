from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel

from hyperliquid_backtest.bootstrap import Toolkit
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.ports import MarketSubscription
from hyperliquid_backtest.domain.market_events import BarInterval
from hyperliquid_backtest.strategies.registry import default_registry


class BacktestRequest(BaseModel):
    config: BacktestConfig


def create_app(runtime_root: str | Path = "var") -> FastAPI:
    toolkit = Toolkit.open_local(runtime_root)
    app = FastAPI(
        title="Hyperliquid Backtest Toolkit",
        version="0.1.0",
        description="Local-only CLI/API framework for Hyperliquid strategy backtests.",
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/v1/strategies")
    async def strategies() -> dict[str, list[str]]:
        return {"strategies": default_registry().names()}

    @app.post("/v1/backtests/validate")
    async def validate(request: BacktestRequest):
        report = await toolkit.backtests.validate_async(request.config)
        return report.model_dump(mode="json")

    @app.post("/v1/backtests/run")
    async def run(request: BacktestRequest):
        try:
            result = await toolkit.backtests.run_async(request.config)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "run_id": result.run_id,
            "summary": result.summary.model_dump(mode="json"),
            "manifest": result.manifest,
        }

    @app.get("/v1/backtests")
    async def list_runs():
        return {"runs": toolkit.backtests.list()}

    @app.get("/v1/backtests/{run_id}")
    async def get_run(run_id: str):
        try:
            return toolkit.backtests.get(run_id).model_dump(mode="json")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/backtests/{run_id}/artifacts/{name}")
    async def artifact(run_id: str, name: str):
        path = toolkit.results.artifact_path(run_id, name)
        return FileResponse(path)

    @app.websocket("/v1/market/stream")
    async def market_stream(
        websocket: WebSocket,
        instruments: Annotated[list[str], Query()],
        channel: Annotated[str, Query()] = "activeAssetCtx",
        interval: Annotated[BarInterval | None, Query()] = None,
    ) -> None:
        await websocket.accept()
        subscriptions = [
            MarketSubscription(instrument_id=instrument_id, channel=channel, interval=interval)
            for instrument_id in instruments
        ]
        try:
            async for event in toolkit.live_market.subscribe(subscriptions):
                await websocket.send_text(json.dumps(event.model_dump(mode="json"), sort_keys=True))
        except WebSocketDisconnect:
            return

    return app

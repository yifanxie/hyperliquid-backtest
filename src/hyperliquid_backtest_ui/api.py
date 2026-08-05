from __future__ import annotations

import base64
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from hyperliquid_backtest.adapters.hyperliquid.rest import HyperliquidInfoClient
from hyperliquid_backtest_ui.models import (
    CommentRequest,
    DeleteRunRequest,
    LegacyImportRequest,
    RunDraft,
)
from hyperliquid_backtest_ui.security import CSRF_HEADER, LocalSecurity, SecurityConfig
from hyperliquid_backtest_ui.series import (
    delete_custom_series,
    series_template,
    store_custom_series,
)
from hyperliquid_backtest_ui.service import UiBacktestService, now_ms


def create_app(
    ui_root: str | Path = "var/ui",
    *,
    core_runtime_root: str | Path = "var",
    legacy_root: str | Path = "backtest_runs",
    host: str = "127.0.0.1",
    port: int = 8765,
    dev_origin: str | None = None,
    timeout_seconds: int = 7200,
) -> FastAPI:
    service = UiBacktestService(
        Path(ui_root),
        core_runtime_root=Path(core_runtime_root),
        legacy_root=Path(legacy_root),
        timeout_seconds=timeout_seconds,
    )
    security = LocalSecurity(SecurityConfig(host=host, port=port, dev_origin=dev_origin))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await service.start()
        try:
            yield
        finally:
            await service.shutdown()

    app = FastAPI(
        title="Hyperliquid Backtest UI API",
        version="0.1.0",
        description="Local single-user UI backend for the Hyperliquid backtest bench.",
        lifespan=lifespan,
    )
    app.state.ui_service = service
    app.state.local_security = security
    app.middleware("http")(security.middleware)

    if dev_origin:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[dev_origin.rstrip("/")],
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=[CSRF_HEADER, "content-type"],
        )

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException):
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return _error(
            exc.status_code,
            detail.get("code", "http_error"),
            detail.get("message", str(exc.detail)),
            detail.get("field_errors", {}),
            detail.get("details", {}),
        )

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(_: Request, exc: RequestValidationError):
        return _error(
            422,
            "validation_error",
            "Request validation failed",
            {".".join(str(part) for part in error["loc"]): error["msg"] for error in exc.errors()},
            {},
        )

    @app.exception_handler(ValidationError)
    async def validation_handler(_: Request, exc: ValidationError):
        return _error(
            422,
            "validation_error",
            "Validation failed",
            {".".join(str(part) for part in error["loc"]): error["msg"] for error in exc.errors()},
            {},
        )

    @app.get("/api/v1/session")
    async def session() -> dict[str, Any]:
        return {
            "csrf_token": security.csrf_token,
            "csrf_header": CSRF_HEADER,
            "capabilities": service.capabilities(),
            "server_time_ms": now_ms(),
        }

    @app.get("/api/v1/capabilities")
    async def capabilities() -> dict[str, Any]:
        return service.capabilities()

    @app.get("/api/v1/instruments")
    async def instruments(network: str = "mainnet", limit: int = 250) -> dict[str, Any]:
        client = HyperliquidInfoClient(network=network)
        items = await client.instruments()
        return {"instruments": [item.model_dump(mode="json") for item in items[:limit]]}

    @app.post("/api/v1/runs/validate")
    async def validate_run(draft: RunDraft):
        return (await service.validate_draft(draft)).model_dump(mode="json")

    @app.post("/api/v1/runs", status_code=202)
    async def create_run(draft: RunDraft):
        try:
            return (await service.create_run(draft)).model_dump(mode="json")
        except ValueError as exc:
            raise _http(422, "run_invalid", str(exc)) from exc

    @app.get("/api/v1/runs")
    async def list_runs(
        cursor: str | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        search: str | None = None,
        status: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        cursor_created_at_ms, cursor_execution_id = _decode_cursor(cursor)
        runs = service.db.list_runs(
            cursor_created_at_ms=cursor_created_at_ms,
            cursor_execution_id=cursor_execution_id,
            limit=limit,
            search=search,
            status=status,
            include_deleted=include_deleted,
        )
        next_cursor = _encode_cursor(runs[-1]) if len(runs) == limit else None
        return {"runs": runs, "next_cursor": next_cursor}

    @app.get("/api/v1/runs/{execution_id}")
    async def get_run(execution_id: str) -> dict[str, Any]:
        try:
            return service.run_detail(execution_id)
        except KeyError as exc:
            raise _http(404, "run_not_found", "Run not found") from exc

    @app.get("/api/v1/runs/{execution_id}/clone-draft")
    async def clone_draft(execution_id: str) -> dict[str, Any]:
        try:
            return service.clone_draft(execution_id)
        except KeyError as exc:
            raise _http(404, "run_not_found", "Run not found") from exc

    @app.get("/api/v1/runs/{execution_id}/chart")
    async def chart(
        execution_id: str,
        max_points: Annotated[int, Query(ge=100, le=100_000)] = 10_000,
    ) -> dict[str, Any]:
        try:
            return service.chart(execution_id, max_points=max_points)
        except KeyError as exc:
            raise _http(404, "run_not_found", "Run not found") from exc

    @app.get("/api/v1/runs/{execution_id}/series-template")
    async def custom_series_template(execution_id: str) -> PlainTextResponse:
        run = service.db.get_run(execution_id)
        if run is None:
            raise _http(404, "run_not_found", "Run not found")
        return PlainTextResponse(series_template(run), media_type="text/csv")

    @app.post("/api/v1/runs/{execution_id}/series")
    async def upload_series(
        execution_id: str,
        request: Request,
        name: Annotated[str, Query(max_length=120)],
        unit: Annotated[str, Query(max_length=40)] = "value",
    ):
        run = service.db.get_run(execution_id)
        if run is None:
            raise _http(404, "run_not_found", "Run not found")
        body = await request.body()
        try:
            return store_custom_series(
                service.db,
                ui_root=service.ui_root,
                run=run,
                body=body,
                name=name,
                unit=unit,
                now_ms=now_ms(),
            ).model_dump(mode="json")
        except ValueError as exc:
            raise _http(422, "series_invalid", str(exc)) from exc

    @app.delete("/api/v1/runs/{execution_id}/series/{series_id}", status_code=204)
    async def delete_series(execution_id: str, series_id: str) -> None:
        run = service.db.get_run(execution_id)
        if run is None:
            raise _http(404, "run_not_found", "Run not found")
        try:
            delete_custom_series(
                service.db,
                ui_root=service.ui_root,
                run=run,
                series_id=series_id,
                now_ms=now_ms(),
            )
        except KeyError as exc:
            raise _http(404, "series_not_found", "Series not found") from exc

    @app.post("/api/v1/runs/{execution_id}/comments")
    @app.patch("/api/v1/runs/{execution_id}/comments")
    async def upsert_comment(execution_id: str, request: CommentRequest):
        if service.db.get_run(execution_id) is None:
            raise _http(404, "run_not_found", "Run not found")
        return service.db.upsert_comment(uuid.uuid4().hex, execution_id, request.body, now_ms())

    @app.post("/api/v1/runs/{execution_id}/delete-intent")
    async def delete_intent(execution_id: str):
        try:
            return service.create_delete_intent(execution_id).model_dump(mode="json")
        except KeyError as exc:
            raise _http(404, "run_not_found", "Run not found") from exc
        except ValueError as exc:
            raise _http(409, "run_not_terminal", str(exc)) from exc

    @app.delete("/api/v1/runs/{execution_id}", status_code=204)
    async def delete_run(
        execution_id: str,
        request: Annotated[DeleteRunRequest, Body()],
    ) -> None:
        try:
            service.delete_run(execution_id, typed_name=request.name, token=request.token)
        except KeyError as exc:
            raise _http(404, "run_not_found", "Run not found") from exc
        except ValueError as exc:
            raise _http(409, "delete_rejected", str(exc)) from exc

    @app.get("/api/v1/runs/{execution_id}/artifacts/{name}")
    async def artifact(execution_id: str, name: str):
        try:
            path, media_type = service.artifact_path(execution_id, name)
            return FileResponse(path, media_type=media_type, filename=name)
        except KeyError as exc:
            raise _http(404, "artifact_not_found", "Artifact not found") from exc
        except PermissionError as exc:
            raise _http(403, "artifact_forbidden", str(exc)) from exc
        except FileNotFoundError as exc:
            raise _http(404, "artifact_missing", "Artifact file is missing") from exc

    @app.post("/api/v1/legacy/import")
    async def import_legacy(request: LegacyImportRequest | None = None) -> dict[str, Any]:
        try:
            source_keys = None
            folder = None
            if request:
                source_keys = request.source_keys or request.engine_run_ids
                folder = request.folder
            return service.import_legacy_runs(source_keys, folder=folder)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_legacy_folder", "message": str(exc)},
            ) from exc

    @app.get("/api/v1/legacy/candidates")
    async def legacy_candidates(
        folder: Annotated[str | None, Query(max_length=500)] = None,
    ) -> dict[str, Any]:
        try:
            return service.legacy_candidates(folder)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_legacy_folder", "message": str(exc)},
            ) from exc

    dist = Path(__file__).resolve().parents[2] / "ui" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="ui")

    return app


def _http(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message, "field_errors": {}, "details": {}},
    )


def _error(
    status_code: int,
    code: str,
    message: str,
    field_errors: dict[str, str],
    details: dict[str, Any],
):
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=status_code,
        content={
            "code": code,
            "message": message,
            "field_errors": field_errors,
            "details": details,
        },
    )


def _encode_cursor(run: dict[str, Any]) -> str:
    payload = {"created_at_ms": run["created_at_ms"], "execution_id": run["execution_id"]}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()


def _decode_cursor(cursor: str | None) -> tuple[int | None, str | None]:
    if not cursor:
        return None, None
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return int(payload["created_at_ms"]), str(payload["execution_id"])
    except Exception as exc:
        raise _http(422, "cursor_invalid", "Cursor is invalid") from exc

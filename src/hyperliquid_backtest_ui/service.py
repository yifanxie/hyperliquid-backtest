from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import shlex
import shutil
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from hyperliquid_backtest.application.backtests import BacktestService
from hyperliquid_backtest.config import BacktestConfig
from hyperliquid_backtest.data.catalog import Catalog
from hyperliquid_backtest.data.storage import encode_json, write_yaml
from hyperliquid_backtest.strategies.descriptors import PARAMETER_MODELS
from hyperliquid_backtest.strategies.registry import default_registry
from hyperliquid_backtest_ui.charts import build_chart
from hyperliquid_backtest_ui.db import UiDatabase
from hyperliquid_backtest_ui.models import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    DeleteIntentResponse,
    RunCreateResponse,
    RunDraft,
    UiRunStatus,
    ValidationResponse,
)

LOG_LIMIT_BYTES = 10 * 1024 * 1024
DELETE_TOKEN_TTL_MS = 5 * 60 * 1000


@dataclass(frozen=True)
class PreparedRun:
    execution_id: str
    execution_root: Path
    runtime_root: Path
    source_config_path: Path
    config: BacktestConfig
    canonical_yaml: str
    canonical_yaml_sha256: str
    command: list[str]
    display_command: str
    prompt: str
    prompt_source: str


class UiBacktestService:
    def __init__(
        self,
        ui_root: Path,
        *,
        core_runtime_root: Path | None = None,
        timeout_seconds: int = 7200,
    ) -> None:
        self.ui_root = ui_root
        self.core_runtime_root = core_runtime_root or Path("var")
        self.timeout_seconds = timeout_seconds
        self.db = UiDatabase(ui_root / "ui.sqlite3")
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.worker_task: asyncio.Task[None] | None = None
        self.active_process: asyncio.subprocess.Process | None = None
        self.active_execution_id: str | None = None
        self.registry = default_registry()
        for child in ("runs", "uploads", "trash", "drafts"):
            (self.ui_root / child).mkdir(parents=True, exist_ok=True)

    async def start(self) -> None:
        now = now_ms()
        self.db.mark_active_interrupted(now)
        self.worker_task = asyncio.create_task(self._worker_loop())

    async def shutdown(self) -> None:
        if self.active_process and self.active_process.returncode is None:
            self.active_process.terminate()
            try:
                await asyncio.wait_for(self.active_process.wait(), timeout=10)
            except TimeoutError:
                self.active_process.kill()
                await self.active_process.wait()
            if self.active_execution_id:
                self.db.update_run(
                    self.active_execution_id,
                    status=UiRunStatus.INTERRUPTED.value,
                    completed_at_ms=now_ms(),
                    updated_at_ms=now_ms(),
                    errors=["UI server shutdown interrupted the subprocess"],
                )
        if self.worker_task:
            self.worker_task.cancel()
            try:
                await self.worker_task
            except asyncio.CancelledError:
                pass

    def capabilities(self) -> dict[str, Any]:
        return {
            "config_schema": BacktestConfig.model_json_schema(),
            "strategies": [
                definition.model_dump(mode="json")
                for definition in self.registry.definitions(ui_only=True)
            ],
            "supported_options": {
                "account_modes": ["standard"],
                "margin_modes": ["cross", "isolated"],
                "sizing_modes": [
                    "fixed_base",
                    "fixed_notional",
                    "equity_notional",
                    "fixed_margin",
                    "equity_margin",
                    "risk",
                    "volatility_notional",
                ],
                "order_types": ["market", "limit"],
                "fill_timing": ["next_bar_open", "same_bar_close"],
                "intrabar_policy": ["pessimistic", "optimistic", "nearest", "reject"],
                "end_of_run": ["force_close", "mark_to_market"],
                "benchmarks": ["BTC", "ETH"],
            },
            "disabled_features": {
                "account_modes": ["unified", "portfolio"],
                "partial_fills": "Partial-fill simulation is reserved but not implemented.",
                "client_output_root": "Output roots are managed by the UI server.",
                "browser_python_uploads": "Custom strategies must be registered Python modules.",
            },
            "decimal_display_places": 4,
        }

    async def validate_draft(self, draft: RunDraft) -> ValidationResponse:
        prepared = self.prepare(draft, execution_id=uuid.uuid4().hex, write_source=False)
        errors, warnings = await self._validate_config(prepared.config)
        if self.db.name_exists(draft.name):
            errors.append("run name already exists")
        return ValidationResponse(
            ok=not errors,
            canonical_yaml=prepared.canonical_yaml,
            display_command=prepared.display_command,
            prompt=prepared.prompt,
            prompt_source=prepared.prompt_source,  # type: ignore[arg-type]
            errors=errors,
            warnings=warnings,
        )

    async def create_run(
        self, draft: RunDraft, *, copied_from: str | None = None
    ) -> RunCreateResponse:
        execution_id = uuid.uuid4().hex
        prepared = self.prepare(draft, execution_id=execution_id, write_source=True)
        errors, warnings = await self._validate_config(prepared.config)
        if errors:
            raise ValueError("; ".join(errors))
        timestamp = now_ms()
        try:
            self.db.insert_run(
                {
                    "execution_id": execution_id,
                    "name": draft.name,
                    "status": UiRunStatus.QUEUED.value,
                    "created_at_ms": timestamp,
                    "queued_at_ms": timestamp,
                    "started_at_ms": None,
                    "completed_at_ms": None,
                    "updated_at_ms": timestamp,
                    "deleted_at_ms": None,
                    "prompt": prepared.prompt,
                    "prompt_source": prepared.prompt_source,
                    "strategy_notes": draft.strategy_notes,
                    "copied_from_execution_id": copied_from,
                    "benchmarks": draft.benchmarks,
                    "canonical_yaml_sha256": prepared.canonical_yaml_sha256,
                    "config": prepared.config.model_dump(mode="json", exclude_none=True),
                    "command": prepared.command,
                    "display_command": prepared.display_command,
                    "engine_run_id": None,
                    "runtime_root": str(prepared.runtime_root),
                    "artifact_root": None,
                    "summary": None,
                    "warnings": warnings,
                    "errors": [],
                    "stdout_path": str(prepared.execution_root / "logs" / "stdout.log"),
                    "stderr_path": str(prepared.execution_root / "logs" / "stderr.log"),
                    "trash_path": None,
                    "original_name": None,
                }
            )
        except Exception as exc:
            shutil.rmtree(prepared.execution_root, ignore_errors=True)
            raise ValueError("run name already exists") from exc
        await self.queue.put(execution_id)
        return RunCreateResponse(
            execution_id=execution_id,
            status=UiRunStatus.QUEUED,
            canonical_yaml_sha256=prepared.canonical_yaml_sha256,
            display_command=prepared.display_command,
        )

    def prepare(self, draft: RunDraft, *, execution_id: str, write_source: bool) -> PreparedRun:
        execution_root = self.ui_root / "runs" / execution_id
        runtime_root = execution_root / "runtime"
        config = draft.config.model_copy(deep=True)
        config.run_name = draft.name
        config.outputs.root = runtime_root
        source_config_path = execution_root / "config.yaml"
        canonical_yaml = canonical_yaml_for(config)
        command = [
            sys.executable,
            "-m",
            "hyperliquid_backtest.interfaces.cli.main",
            "backtest",
            "run",
            str(source_config_path),
            "--var-root",
            str(runtime_root),
            "--json",
        ]
        if write_source:
            execution_root.mkdir(parents=True, exist_ok=False)
            (execution_root / "logs").mkdir(parents=True, exist_ok=True)
            runtime_root.mkdir(parents=True, exist_ok=True)
            write_yaml(source_config_path, config.model_dump(mode="json", exclude_none=True))
        prompt = (draft.prompt or "").strip()
        prompt_source = "user" if prompt else "generated"
        if not prompt:
            prompt = generated_prompt(config)
        return PreparedRun(
            execution_id=execution_id,
            execution_root=execution_root,
            runtime_root=runtime_root,
            source_config_path=source_config_path,
            config=config,
            canonical_yaml=canonical_yaml,
            canonical_yaml_sha256=hashlib.sha256(canonical_yaml.encode("utf-8")).hexdigest(),
            command=command,
            display_command=shlex.join(command),
            prompt=prompt,
            prompt_source=prompt_source,
        )

    async def _validate_config(self, config: BacktestConfig) -> tuple[list[str], list[str]]:
        errors: list[str] = []
        warnings: list[str] = []
        if config.account.account_mode.value != "standard":
            errors.append("UI v1 supports standard account mode only")
        if config.execution.allow_partial_fills:
            errors.append("partial fills are not implemented")
        definition = self.registry.definition(config.strategy.name)
        if definition is None or not definition.ui_supported:
            errors.append(f"strategy '{config.strategy.name}' is not UI-supported")
        parameter_model = PARAMETER_MODELS.get(config.strategy.name)
        if parameter_model is not None:
            try:
                parameter_model.model_validate(config.strategy.params)
            except Exception as exc:
                errors.append(f"strategy params invalid: {exc}")
        if errors:
            return errors, warnings
        report = await BacktestService(config.outputs.root).validate_async(config)
        warnings.extend(report.warnings)
        errors.extend(report.errors)
        return errors, warnings

    async def _worker_loop(self) -> None:
        while True:
            execution_id = await self.queue.get()
            try:
                await self._run_execution(execution_id)
            finally:
                self.queue.task_done()

    async def _run_execution(self, execution_id: str) -> None:
        run = self.db.get_run(execution_id)
        if run is None or run["status"] != UiRunStatus.QUEUED.value:
            return
        timestamp = now_ms()
        self.db.update_run(
            execution_id,
            status=UiRunStatus.RUNNING.value,
            started_at_ms=timestamp,
            updated_at_ms=timestamp,
        )
        self.active_execution_id = execution_id
        stdout_path = Path(str(run["stdout_path"]))
        stderr_path = Path(str(run["stderr_path"]))
        stdout_path.parent.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        src_root = Path(__file__).resolve().parents[1]
        env["PYTHONPATH"] = (
            str(src_root)
            if not env.get("PYTHONPATH")
            else f"{src_root}{os.pathsep}{env['PYTHONPATH']}"
        )
        process: asyncio.subprocess.Process | None = None
        errors: list[str] = []
        try:
            process = await asyncio.create_subprocess_exec(
                *[str(part) for part in run["command"]],
                cwd=src_root.parent,
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self.active_process = process
            stdout_task = asyncio.create_task(_copy_stream(process.stdout, stdout_path))
            stderr_task = asyncio.create_task(_copy_stream(process.stderr, stderr_path))
            try:
                return_code = await asyncio.wait_for(process.wait(), timeout=self.timeout_seconds)
            except TimeoutError:
                errors.append(f"run exceeded timeout of {self.timeout_seconds} seconds")
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=10)
                except TimeoutError:
                    process.kill()
                    await process.wait()
                return_code = process.returncode or 124
            await asyncio.gather(stdout_task, stderr_task)
            await self._finish_process_run(execution_id, run, return_code, errors)
        except Exception as exc:
            errors.append(str(exc))
            self.db.update_run(
                execution_id,
                status=UiRunStatus.FAILED.value,
                completed_at_ms=now_ms(),
                updated_at_ms=now_ms(),
                errors=errors,
            )
        finally:
            self.active_process = None
            self.active_execution_id = None

    async def _finish_process_run(
        self,
        execution_id: str,
        run: dict[str, Any],
        return_code: int,
        errors: list[str],
    ) -> None:
        runtime_root = Path(str(run["runtime_root"]))
        artifact_root, summary = _find_engine_result(runtime_root)
        artifacts = []
        if artifact_root is not None:
            artifacts = _registered_artifacts(artifact_root)
        artifacts.extend(
            [
                {"name": "stdout.log", "path": run["stdout_path"], "content_type": "text/plain"},
                {"name": "stderr.log", "path": run["stderr_path"], "content_type": "text/plain"},
            ]
        )
        self.db.add_artifacts(execution_id, artifacts)
        if return_code != 0:
            errors.append(
                _tail(Path(str(run["stderr_path"])))
                or _tail(Path(str(run["stdout_path"])))
                or "subprocess failed"
            )
        warnings = list(run.get("warnings") or [])
        status = (
            UiRunStatus.COMPLETED_WITH_WARNINGS.value
            if return_code == 0 and warnings
            else UiRunStatus.COMPLETED.value
            if return_code == 0
            else UiRunStatus.FAILED.value
        )
        self.db.update_run(
            execution_id,
            status=status,
            completed_at_ms=now_ms(),
            updated_at_ms=now_ms(),
            engine_run_id=summary.get("run_id") if summary else None,
            artifact_root=str(artifact_root) if artifact_root else None,
            summary=summary,
            errors=errors,
        )

    def run_detail(self, execution_id: str) -> dict[str, Any]:
        run = self.db.get_run(execution_id)
        if run is None:
            raise KeyError("run not found")
        return {
            **run,
            "artifacts": self.db.list_artifacts(execution_id),
            "comment": self.db.latest_comment(execution_id),
            "series": self.db.list_series(execution_id),
        }

    def clone_draft(self, execution_id: str) -> dict[str, Any]:
        run = self.run_detail(execution_id)
        config = dict(run["config"])
        config["run_name"] = ""
        config["outputs"] = {
            "root": "var",
            "formats": config.get("outputs", {}).get("formats", ["jsonl"]),
        }
        params = dict(config.get("strategy", {}).get("params") or {})
        for key in (
            "selected_instruments_by_entry_date",
            "selection_records",
            "resolved_instrument_metadata",
        ):
            params.pop(key, None)
        config.setdefault("strategy", {})["params"] = params
        return {
            "name": "",
            "prompt": run["prompt"] if run["prompt_source"] == "user" else "",
            "strategy_notes": run.get("strategy_notes"),
            "benchmarks": run.get("benchmarks") or ["BTC", "ETH"],
            "config": config,
            "copied_from_execution_id": execution_id,
        }

    def chart(self, execution_id: str, max_points: int = 10_000) -> dict[str, Any]:
        run = self.db.get_run(execution_id)
        if run is None:
            raise KeyError("run not found")
        return build_chart(self.db, run, max_points=max_points).model_dump(mode="json")

    def create_delete_intent(self, execution_id: str) -> DeleteIntentResponse:
        run = self.db.get_run(execution_id)
        if run is None:
            raise KeyError("run not found")
        if run["status"] in ACTIVE_STATUSES:
            raise ValueError("active runs cannot be deleted")
        token = base64.urlsafe_b64encode(os.urandom(18)).decode("ascii").rstrip("=")
        expires_at_ms = now_ms() + DELETE_TOKEN_TTL_MS
        self.db.insert_delete_intent(
            {
                "intent_id": uuid.uuid4().hex,
                "execution_id": execution_id,
                "token_hash": _token_hash(token),
                "expires_at_ms": expires_at_ms,
                "used_at_ms": None,
            }
        )
        return DeleteIntentResponse(
            execution_id=execution_id, token=token, expires_at_ms=expires_at_ms
        )

    def delete_run(self, execution_id: str, *, typed_name: str, token: str) -> None:
        run = self.db.get_run(execution_id)
        if run is None:
            raise KeyError("run not found")
        if run["status"] not in TERMINAL_STATUSES:
            raise ValueError("only terminal runs can be deleted")
        if typed_name != run["name"]:
            raise ValueError("typed name does not match")
        timestamp = now_ms()
        if not self.db.consume_delete_intent(execution_id, _token_hash(token), timestamp):
            raise ValueError("delete token is invalid or expired")
        execution_root = self.ui_root / "runs" / execution_id
        trash_path = self.ui_root / "trash" / execution_id
        if execution_root.exists():
            trash_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(execution_root), str(trash_path))
        self.db.update_run(
            execution_id,
            status=UiRunStatus.DELETED.value,
            deleted_at_ms=timestamp,
            updated_at_ms=timestamp,
            trash_path=str(trash_path),
        )

    def artifact_path(self, execution_id: str, name: str) -> tuple[Path, str]:
        run = self.db.get_run(execution_id, include_deleted=False)
        if run is None:
            raise KeyError("run not found")
        artifact = self.db.get_artifact(execution_id, name)
        if artifact is None:
            raise KeyError("artifact not found")
        path = Path(str(artifact["path"])).resolve()
        allowed_root = (self.ui_root / "runs" / execution_id).resolve()
        if not str(path).startswith(str(allowed_root)):
            raise PermissionError("artifact path is outside the run directory")
        if not path.exists():
            raise FileNotFoundError("artifact file is missing")
        return path, str(artifact["content_type"])

    def import_legacy_runs(self) -> dict[str, Any]:
        catalog_path = self.core_runtime_root / "catalog.sqlite3"
        if not catalog_path.exists():
            return {"imported": 0, "runs": [], "message": "core catalog not found"}
        catalog = Catalog(catalog_path)
        imported = []
        timestamp = now_ms()
        for legacy in catalog.list_runs():
            engine_run_id = legacy["run_id"]
            artifact_root = Path(str(legacy["root"])) / "runs" / engine_run_id
            summary = _read_json(artifact_root / "summary.json")
            name = _unique_name(
                self.db, str(legacy.get("run_name") or engine_run_id), suffix="legacy"
            )
            execution_id = uuid.uuid4().hex
            config_path = artifact_root / "config.yaml"
            config_payload = _read_yaml(config_path) if config_path.exists() else {}
            canonical = yaml.safe_dump(encode_json(config_payload), sort_keys=True)
            warnings = [
                f"legacy import retrieved at {_iso_ms(timestamp)}",
                "legacy run was imported without rerunning the simulation",
            ]
            if not config_payload:
                warnings.append("missing original config.yaml")
            self.db.insert_run(
                {
                    "execution_id": execution_id,
                    "name": name,
                    "status": legacy.get("status") or UiRunStatus.COMPLETED.value,
                    "created_at_ms": int(legacy.get("created_at_ms") or timestamp),
                    "queued_at_ms": None,
                    "started_at_ms": None,
                    "completed_at_ms": legacy.get("completed_at_ms"),
                    "updated_at_ms": timestamp,
                    "deleted_at_ms": None,
                    "prompt": "",
                    "prompt_source": "generated",
                    "strategy_notes": "Imported from the core backtest catalog.",
                    "copied_from_execution_id": None,
                    "benchmarks": ["BTC", "ETH"],
                    "canonical_yaml_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
                    "config": config_payload,
                    "command": ["legacy-import", engine_run_id],
                    "display_command": shlex.join(["legacy-import", engine_run_id]),
                    "engine_run_id": engine_run_id,
                    "runtime_root": str(legacy["root"]),
                    "artifact_root": str(artifact_root),
                    "summary": summary,
                    "warnings": warnings,
                    "errors": [],
                    "stdout_path": None,
                    "stderr_path": None,
                    "trash_path": None,
                    "original_name": legacy.get("run_name"),
                }
            )
            self.db.add_artifacts(execution_id, _registered_artifacts(artifact_root))
            imported.append(
                {"execution_id": execution_id, "name": name, "engine_run_id": engine_run_id}
            )
        return {"imported": len(imported), "runs": imported}


def canonical_yaml_for(config: BacktestConfig) -> str:
    return yaml.safe_dump(
        encode_json(config.model_dump(mode="json", exclude_none=True)), sort_keys=True
    )


def generated_prompt(config: BacktestConfig) -> str:
    instruments = ", ".join(config.data.instruments)
    interval_window = (
        f"{config.data.interval.value} bars from "
        f"{config.data.start.isoformat()} to {config.data.end.isoformat()}"
    )
    return (
        f"{config.strategy.name} on {instruments}; "
        f"{interval_window}; "
        f"start {config.account.initial_balance} USDC, {config.sizing.mode}={config.sizing.value}, "
        f"{config.account.margin_mode.value} margin at {config.account.leverage}x."
    )


def now_ms() -> int:
    return int(datetime.now(tz=UTC).timestamp() * 1000)


async def _copy_stream(
    stream: asyncio.StreamReader | None,
    path: Path,
    limit: int = LOG_LIMIT_BYTES,
) -> None:
    if stream is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    truncated = False
    with path.open("wb") as handle:
        while True:
            chunk = await stream.read(65536)
            if not chunk:
                break
            remaining = limit - written
            if remaining > 0:
                handle.write(chunk[:remaining])
                written += min(len(chunk), remaining)
            if len(chunk) > remaining and not truncated:
                handle.write(b"\n[truncated at 10 MiB]\n")
                truncated = True


def _find_engine_result(runtime_root: Path) -> tuple[Path | None, dict[str, Any] | None]:
    runs_dir = runtime_root / "runs"
    if not runs_dir.exists():
        return None, None
    candidates = sorted(
        (path for path in runs_dir.iterdir() if path.is_dir()),
        key=lambda path: path.stat().st_mtime,
    )
    if not candidates:
        return None, None
    artifact_root = candidates[-1]
    return artifact_root, _read_json(artifact_root / "summary.json")


def _registered_artifacts(artifact_root: Path) -> list[dict[str, Any]]:
    content_types = {
        ".json": "application/json",
        ".jsonl": "application/x-ndjson",
        ".yaml": "application/yaml",
        ".yml": "application/yaml",
        ".csv": "text/csv",
        ".parquet": "application/vnd.apache.parquet",
        ".log": "text/plain",
    }
    artifacts = []
    if not artifact_root.exists():
        return artifacts
    for path in sorted(item for item in artifact_root.iterdir() if item.is_file()):
        artifacts.append(
            {
                "name": path.name,
                "path": str(path),
                "content_type": content_types.get(path.suffix, "application/octet-stream"),
            }
        )
    return artifacts


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}
    return payload if isinstance(payload, dict) else {}


def _tail(path: Path, limit: int = 4000) -> str:
    if not path.exists():
        return ""
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        handle.seek(max(size - limit, 0))
        return handle.read().decode("utf-8", errors="replace").strip()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _unique_name(db: UiDatabase, name: str, *, suffix: str) -> str:
    candidate = name
    index = 2
    while db.name_exists(candidate):
        candidate = f"{name} ({suffix} {index})"
        index += 1
    return candidate


def _iso_ms(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp / 1000, tz=UTC).isoformat().replace("+00:00", "Z")

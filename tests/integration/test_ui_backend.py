from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from fastapi.testclient import TestClient

from hyperliquid_backtest.data.storage import write_jsonl, write_parquet
from hyperliquid_backtest_ui.api import create_app
from hyperliquid_backtest_ui.charts import build_chart
from hyperliquid_backtest_ui.db import UiDatabase
from hyperliquid_backtest_ui.models import UiRunStatus


def _draft(name: str) -> dict:
    return {
        "name": name,
        "prompt": "",
        "strategy_notes": "test",
        "benchmarks": ["BTC", "ETH"],
        "config": {
            "version": 1,
            "run_name": name,
            "data": {
                "mode": "synthetic",
                "instruments": ["hyperliquid:mainnet:perp:default:BTC"],
                "interval": "1m",
                "start": "2026-01-01T00:00:00Z",
                "end": "2026-01-01T00:03:00Z",
                "synthetic": {"start_price": "100", "bars": 3, "step": "1"},
                "strict": False,
            },
            "account": {
                "initial_balance": "10000",
                "account_mode": "standard",
                "margin_mode": "cross",
                "leverage": 1,
            },
            "strategy": {"name": "buy_and_hold", "params": {"side": "long"}},
            "sizing": {"mode": "fixed_notional", "value": "100"},
            "execution": {
                "order_type": "market",
                "fill_timing": "next_bar_open",
                "intrabar_policy": "pessimistic",
                "slippage_bps": "0",
                "end_of_run": "force_close",
                "allow_partial_fills": False,
            },
            "costs": {"maker_fee_bps": "1.5", "taker_fee_bps": "4.5", "funding": False},
            "risk": {"take_profit_pct": None, "stop_loss_pct": None, "liquidation": True},
            "outputs": {"root": "server-managed", "formats": ["jsonl"]},
            "seed": 1,
        },
    }


def test_ui_security_requires_host_and_csrf(tmp_path: Path) -> None:
    app = create_app(tmp_path / "ui", host="127.0.0.1", port=8765)
    with TestClient(app) as client:
        assert client.get("/api/v1/session").status_code == 400

        headers = {"host": "127.0.0.1:8765"}
        session = client.get("/api/v1/session", headers=headers).json()
        assert "csrf_token" in session
        blocked = client.post("/api/v1/runs/validate", json=_draft("secure"), headers=headers)
        assert blocked.status_code == 403

        headers["x-hlbt-csrf-token"] = session["csrf_token"]
        allowed = client.post("/api/v1/runs/validate", json=_draft("secure"), headers=headers)
        assert allowed.status_code == 200


def test_legacy_folder_runs_are_selectable_and_imported_once(tmp_path: Path) -> None:
    legacy_root = tmp_path / "backtest_runs"
    source_dir = legacy_root / "legacy_run"
    results_root = source_dir / "results"
    artifact_root = results_root / "runs" / "legacy-1"
    artifact_root.mkdir(parents=True)
    (source_dir / "input.yaml").write_text(
        "run_name: legacy_fixture\nversion: 1\n", encoding="utf-8"
    )
    (source_dir / "original_prompt.md").write_text(
        "# Original Backtest Prompt\n\nRun the legacy fixture.\n", encoding="utf-8"
    )
    (source_dir / "test_summary.md").write_text("# Legacy summary\n", encoding="utf-8")
    (artifact_root / "summary.json").write_text(
        json.dumps({"run_id": "legacy-1", "initial_balance": "10000"}), encoding="utf-8"
    )
    write_jsonl(artifact_root / "equity.jsonl", [{"timestamp": 1000, "equity": "10000"}])
    write_jsonl(artifact_root / "fills.jsonl", [])

    second_source_dir = legacy_root / "legacy_run_2"
    second_artifact_root = second_source_dir / "results" / "runs" / "legacy-2"
    second_artifact_root.mkdir(parents=True)
    (second_source_dir / "input.yaml").write_text(
        "run_name: legacy_fixture\nversion: 1\n", encoding="utf-8"
    )
    (second_source_dir / "original_prompt.md").write_text(
        "# Original Backtest Prompt\n\nRun the second legacy fixture.\n",
        encoding="utf-8",
    )
    (second_artifact_root / "summary.json").write_text(
        json.dumps({"run_id": "legacy-2", "initial_balance": "10000"}), encoding="utf-8"
    )
    write_jsonl(second_artifact_root / "equity.jsonl", [{"timestamp": 2000, "equity": "10000"}])
    write_jsonl(second_artifact_root / "fills.jsonl", [])

    app = create_app(tmp_path / "ui", legacy_root=legacy_root)
    headers = {"host": "127.0.0.1:8765"}
    with TestClient(app) as client:
        session = client.get("/api/v1/session", headers=headers).json()
        headers["x-hlbt-csrf-token"] = session["csrf_token"]

        candidates = client.get("/api/v1/legacy/candidates", headers=headers)
        assert candidates.status_code == 200
        assert candidates.json()["import_root"] == "backtest_runs"
        assert candidates.json()["folders"][0]["path"] == "legacy_run"
        assert candidates.json()["runs"][0]["source_folder"] == "legacy_run"
        assert candidates.json()["runs"][0]["has_config"] is True
        assert candidates.json()["runs"][0]["has_prompt"] is True
        source_key = candidates.json()["runs"][0]["source_key"]

        scoped = client.get("/api/v1/legacy/candidates?folder=legacy_run", headers=headers)
        assert scoped.status_code == 200
        assert scoped.json()["folder"] == "legacy_run"
        assert scoped.json()["parent_folder"] == ""
        assert scoped.json()["runs"][0]["source_key"] == source_key

        blocked = client.get("/api/v1/legacy/candidates?folder=../outside", headers=headers)
        assert blocked.status_code == 400

        imported = client.post(
            "/api/v1/legacy/import",
            json={"source_keys": [source_key]},
            headers=headers,
        )
        assert imported.status_code == 200
        assert imported.json()["imported"] == 1
        execution_id = imported.json()["runs"][0]["execution_id"]

        detail = client.get(f"/api/v1/runs/{execution_id}", headers=headers)
        assert detail.status_code == 200
        payload = detail.json()
        assert payload["prompt"].endswith("Run the legacy fixture.")
        assert payload["config"]["run_name"] == "legacy_fixture"
        artifact_names = {artifact["name"] for artifact in payload["artifacts"]}
        assert {"summary.json", "legacy_input.yaml", "original_prompt.md"} <= artifact_names
        assert client.get(
            f"/api/v1/runs/{execution_id}/artifacts/summary.json", headers=headers
        ).status_code == 200

        repeated = client.post(
            "/api/v1/legacy/import",
            json={"source_keys": [source_key]},
            headers=headers,
        )
        assert repeated.status_code == 200
        assert repeated.json()["imported"] == 0
        assert repeated.json()["already_imported"] == 1
        assert len(client.get("/api/v1/runs", headers=headers).json()["runs"]) == 1

        app.state.ui_service.db.update_run(
            execution_id,
            deleted_at_ms=3,
            status=UiRunStatus.DELETED.value,
        )
        after_delete = client.get("/api/v1/legacy/candidates", headers=headers)
        assert after_delete.status_code == 200
        assert after_delete.json()["runs"][0]["imported"] is False

        reimported = client.post(
            "/api/v1/legacy/import",
            json={"source_keys": [source_key]},
            headers=headers,
        )
        assert reimported.status_code == 200
        assert reimported.json()["imported"] == 1
        assert reimported.json()["runs"][0]["name"] == "legacy_fixture"

        second_source_key = candidates.json()["runs"][1]["source_key"]
        imported_second = client.post(
            "/api/v1/legacy/import",
            json={"source_keys": [second_source_key]},
            headers=headers,
        )
        assert imported_second.status_code == 200
        assert imported_second.json()["runs"][0]["name"] == "legacy_fixture"
        assert len(client.get("/api/v1/runs", headers=headers).json()["runs"]) == 2
        assert len(app.state.ui_service.db.list_runs(include_deleted=True)) == 3


def test_delete_run_accepts_confirmation_token_without_name(tmp_path: Path) -> None:
    app = create_app(tmp_path / "ui", host="127.0.0.1", port=8765)
    app.state.ui_service.db.insert_run(_minimal_run("delete-1", "delete me"))
    headers = {"host": "127.0.0.1:8765"}
    with TestClient(app) as client:
        session = client.get("/api/v1/session", headers=headers).json()
        headers["x-hlbt-csrf-token"] = session["csrf_token"]
        intent = client.post(
            "/api/v1/runs/delete-1/delete-intent", headers=headers, json={}
        )
        assert intent.status_code == 200
        deleted = client.request(
            "DELETE",
            "/api/v1/runs/delete-1",
            headers=headers,
            json={"token": intent.json()["token"]},
        )
        assert deleted.status_code == 204
        assert client.get("/api/v1/runs", headers=headers).json()["runs"] == []
        tombstone = app.state.ui_service.db.get_run("delete-1", include_deleted=True)
        assert tombstone is not None
        assert tombstone["status"] == UiRunStatus.DELETED.value


def test_ui_run_uses_distinct_runtime_roots_for_same_draft(tmp_path: Path) -> None:
    app = create_app(tmp_path / "ui", host="127.0.0.1", port=8765, timeout_seconds=30)
    headers = {"host": "127.0.0.1:8765"}
    with TestClient(app) as client:
        session = client.get("/api/v1/session", headers=headers).json()
        headers["x-hlbt-csrf-token"] = session["csrf_token"]

        first = client.post("/api/v1/runs", json=_draft("same-a"), headers=headers)
        second = client.post("/api/v1/runs", json=_draft("same-b"), headers=headers)
        assert first.status_code == 202
        assert second.status_code == 202

        first_id = first.json()["execution_id"]
        second_id = second.json()["execution_id"]
        first_run = _wait_complete(client, first_id, headers)
        second_run = _wait_complete(client, second_id, headers)

        assert first_run["runtime_root"] != second_run["runtime_root"]
        assert Path(first_run["artifact_root"]).exists()
        assert Path(second_run["artifact_root"]).exists()
        assert first_run["artifact_root"] != second_run["artifact_root"]


def test_unicode_normalized_names_are_unique(tmp_path: Path) -> None:
    db = UiDatabase(tmp_path / "ui.sqlite3")
    payload = _minimal_run("1", "A")
    db.insert_run(payload)
    duplicate = _minimal_run("2", "Ａ")

    try:
        db.insert_run(duplicate)
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("expected normalized-name uniqueness to reject duplicate")


def test_chart_counts_multiple_realized_fills_inside_one_bar(tmp_path: Path) -> None:
    db = UiDatabase(tmp_path / "ui.sqlite3")
    artifact_root = tmp_path / "runs" / "run_x"
    write_parquet(
        artifact_root / "candles.parquet",
        [
            {
                "instrument_id": "hyperliquid:mainnet:perp:default:BTC",
                "open_time": 1000,
                "close_time": 2000,
                "close": "100",
            },
            {
                "instrument_id": "hyperliquid:mainnet:perp:default:BTC",
                "open_time": 2000,
                "close_time": 3000,
                "close": "101",
            },
        ],
    )
    write_jsonl(
        artifact_root / "equity.jsonl",
        [
            {"timestamp": 1000, "equity": "10000"},
            {"timestamp": 2000, "equity": "10003"},
        ],
    )
    write_jsonl(
        artifact_root / "fills.jsonl",
        [
            {"timestamp": 1500, "fill_id": "a", "realized_pnl": "1"},
            {"timestamp": 1600, "fill_id": "b", "realized_pnl": "2"},
            {"timestamp": 1700, "fill_id": "c", "realized_pnl": "-1"},
        ],
    )
    run = _minimal_run("chart", "chart")
    run["artifact_root"] = str(artifact_root)
    run["summary"] = {"initial_balance": "10000"}
    db.insert_run(run)

    persisted = db.get_run("chart")
    assert persisted is not None
    chart = build_chart(db, persisted)

    wins = next(series for series in chart.series if series.id == "winning_realized_fills")
    losses = next(series for series in chart.series if series.id == "losing_realized_fills")
    assert wins.points[0].value == 2
    assert losses.points[0].value == 1


def _wait_complete(client: TestClient, execution_id: str, headers: dict[str, str]) -> dict:
    deadline = time.time() + 20
    while time.time() < deadline:
        response = client.get(f"/api/v1/runs/{execution_id}", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        if payload["status"] not in {"queued", "running"}:
            assert payload["status"] in {"completed", "completed_with_warnings"}
            return payload
        time.sleep(0.2)
    raise AssertionError("run did not complete")


def _minimal_run(execution_id: str, name: str) -> dict:
    return {
        "execution_id": execution_id,
        "name": name,
        "status": UiRunStatus.COMPLETED.value,
        "created_at_ms": 1,
        "queued_at_ms": None,
        "started_at_ms": None,
        "completed_at_ms": 1,
        "updated_at_ms": 1,
        "deleted_at_ms": None,
        "prompt": "",
        "prompt_source": "generated",
        "strategy_notes": None,
        "copied_from_execution_id": None,
        "benchmarks": ["BTC", "ETH"],
        "canonical_yaml_sha256": "hash",
        "config": _draft(name)["config"],
        "command": ["test"],
        "display_command": "test",
        "engine_run_id": None,
        "runtime_root": str(Path("runtime")),
        "artifact_root": None,
        "summary": None,
        "warnings": [],
        "errors": [],
        "stdout_path": None,
        "stderr_path": None,
        "trash_path": None,
        "original_name": None,
    }

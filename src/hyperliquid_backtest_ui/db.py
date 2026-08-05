from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from hyperliquid_backtest.data.storage import encode_json
from hyperliquid_backtest_ui.models import ACTIVE_STATUSES, UiRunStatus

SCHEMA_VERSION = 1


MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE IF NOT EXISTS ui_runs (
        execution_id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        normalized_name TEXT NOT NULL UNIQUE,
        status TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL,
        queued_at_ms INTEGER,
        started_at_ms INTEGER,
        completed_at_ms INTEGER,
        updated_at_ms INTEGER NOT NULL,
        deleted_at_ms INTEGER,
        prompt TEXT NOT NULL,
        prompt_source TEXT NOT NULL,
        strategy_notes TEXT,
        copied_from_execution_id TEXT,
        benchmarks_json TEXT NOT NULL,
        canonical_yaml_sha256 TEXT NOT NULL,
        config_json TEXT NOT NULL,
        command_json TEXT NOT NULL,
        display_command TEXT NOT NULL,
        engine_run_id TEXT,
        runtime_root TEXT NOT NULL,
        artifact_root TEXT,
        summary_json TEXT,
        warnings_json TEXT NOT NULL,
        errors_json TEXT NOT NULL,
        stdout_path TEXT,
        stderr_path TEXT,
        trash_path TEXT,
        original_name TEXT
    );

    CREATE TABLE IF NOT EXISTS ui_artifacts (
        execution_id TEXT NOT NULL,
        name TEXT NOT NULL,
        path TEXT NOT NULL,
        content_type TEXT NOT NULL,
        incomplete INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (execution_id, name)
    );

    CREATE TABLE IF NOT EXISTS run_comments (
        comment_id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL,
        body TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL,
        updated_at_ms INTEGER NOT NULL,
        deleted_at_ms INTEGER
    );

    CREATE TABLE IF NOT EXISTS run_series (
        series_id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL,
        name TEXT NOT NULL,
        unit TEXT NOT NULL,
        checksum TEXT NOT NULL,
        raw_path TEXT NOT NULL,
        normalized_path TEXT NOT NULL,
        columns_json TEXT NOT NULL,
        validation_json TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL,
        deleted_at_ms INTEGER
    );

    CREATE TABLE IF NOT EXISTS delete_intents (
        intent_id TEXT PRIMARY KEY,
        execution_id TEXT NOT NULL,
        token_hash TEXT NOT NULL,
        expires_at_ms INTEGER NOT NULL,
        used_at_ms INTEGER
    );

    CREATE INDEX IF NOT EXISTS idx_ui_runs_created
        ON ui_runs(created_at_ms DESC, execution_id DESC);
    CREATE INDEX IF NOT EXISTS idx_ui_runs_status ON ui_runs(status);
    CREATE INDEX IF NOT EXISTS idx_run_comments_execution ON run_comments(execution_id);
    CREATE INDEX IF NOT EXISTS idx_run_series_execution ON run_series(execution_id);
    CREATE INDEX IF NOT EXISTS idx_delete_intents_execution ON delete_intents(execution_id);
    """,
}


JSON_FIELDS = {
    "benchmarks_json": "benchmarks",
    "config_json": "config",
    "command_json": "command",
    "summary_json": "summary",
    "warnings_json": "warnings",
    "errors_json": "errors",
    "columns_json": "columns",
    "validation_json": "validation",
}


def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


class UiDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrate()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def migrate(self) -> None:
        with self._connect() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            for next_version in range(version + 1, SCHEMA_VERSION + 1):
                connection.executescript(MIGRATIONS[next_version])
                connection.execute(f"PRAGMA user_version={next_version}")

    def mark_active_interrupted(self, now_ms: int) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE ui_runs
                SET status = ?, completed_at_ms = ?, updated_at_ms = ?,
                    errors_json = ?
                WHERE status IN (?, ?)
                """,
                (
                    UiRunStatus.INTERRUPTED.value,
                    now_ms,
                    now_ms,
                    _json(["UI server restarted before this job completed"]),
                    UiRunStatus.QUEUED.value,
                    UiRunStatus.RUNNING.value,
                ),
            )
            return cursor.rowcount

    def insert_run(self, values: dict[str, Any]) -> None:
        payload = dict(values)
        # Importers may provide a unique internal key while preserving the
        # original display name (for example, when two legacy runs share the
        # same run_name). Normal UI-created runs continue to use the normal
        # NFKC/case-folded name and therefore retain the database uniqueness
        # guarantee.
        if "normalized_name" not in payload:
            payload["normalized_name"] = normalize_name(str(payload["name"]))
        for field in ("benchmarks", "config", "command", "summary", "warnings", "errors"):
            if field in payload:
                payload[f"{field}_json"] = _json(payload.pop(field))
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO ui_runs (
                    execution_id, name, normalized_name, status, created_at_ms,
                    queued_at_ms, started_at_ms, completed_at_ms, updated_at_ms,
                    deleted_at_ms, prompt, prompt_source, strategy_notes,
                    copied_from_execution_id, benchmarks_json,
                    canonical_yaml_sha256, config_json, command_json,
                    display_command, engine_run_id, runtime_root, artifact_root,
                    summary_json, warnings_json, errors_json, stdout_path,
                    stderr_path, trash_path, original_name
                )
                VALUES (
                    :execution_id, :name, :normalized_name, :status, :created_at_ms,
                    :queued_at_ms, :started_at_ms, :completed_at_ms, :updated_at_ms,
                    :deleted_at_ms, :prompt, :prompt_source, :strategy_notes,
                    :copied_from_execution_id, :benchmarks_json,
                    :canonical_yaml_sha256, :config_json, :command_json,
                    :display_command, :engine_run_id, :runtime_root, :artifact_root,
                    :summary_json, :warnings_json, :errors_json, :stdout_path,
                    :stderr_path, :trash_path, :original_name
                )
                """,
                payload,
            )

    def name_exists(self, name: str) -> bool:
        normalized = normalize_name(name)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM ui_runs WHERE normalized_name = ? LIMIT 1",
                (normalized,),
            ).fetchone()
        return row is not None

    def get_run(self, execution_id: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        where = "execution_id = ?"
        params: list[Any] = [execution_id]
        if not include_deleted:
            where += " AND deleted_at_ms IS NULL"
        with self._connect() as connection:
            row = connection.execute(f"SELECT * FROM ui_runs WHERE {where}", params).fetchone()
        return _decode(row) if row else None

    def get_run_by_engine_id(
        self,
        engine_run_id: str,
        *,
        include_deleted: bool = True,
    ) -> dict[str, Any] | None:
        """Return the UI record for an imported/core engine run, including tombstones."""
        where = "engine_run_id = ?"
        params: list[Any] = [engine_run_id]
        if not include_deleted:
            where += " AND deleted_at_ms IS NULL"
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT * FROM ui_runs
                WHERE {where}
                ORDER BY created_at_ms DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        return _decode(row) if row else None

    def get_run_by_legacy_source_key(
        self,
        source_key: str,
        *,
        include_deleted: bool = True,
    ) -> dict[str, Any] | None:
        where = "command_json = ?"
        params: list[Any] = [_json(["legacy-import", source_key])]
        if not include_deleted:
            where += " AND deleted_at_ms IS NULL"
        with self._connect() as connection:
            row = connection.execute(
                f"""
                SELECT * FROM ui_runs
                WHERE {where}
                ORDER BY created_at_ms DESC
                LIMIT 1
                """,
                params,
            ).fetchone()
        return _decode(row) if row else None

    def list_runs(
        self,
        *,
        cursor_created_at_ms: int | None = None,
        cursor_execution_id: str | None = None,
        limit: int = 50,
        search: str | None = None,
        status: str | None = None,
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        clauses = []
        params: list[Any] = []
        if not include_deleted:
            clauses.append("deleted_at_ms IS NULL")
        if cursor_created_at_ms is not None and cursor_execution_id is not None:
            clauses.append("(created_at_ms < ? OR (created_at_ms = ? AND execution_id < ?))")
            params.extend([cursor_created_at_ms, cursor_created_at_ms, cursor_execution_id])
        if search:
            clauses.append("(normalized_name LIKE ? OR prompt LIKE ?)")
            like = f"%{normalize_name(search)}%"
            params.extend([like, f"%{search}%"])
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM ui_runs
                {where}
                ORDER BY created_at_ms DESC, execution_id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [_decode(row) for row in rows]

    def update_run(self, execution_id: str, **values: Any) -> None:
        if not values:
            return
        payload: dict[str, Any] = {}
        assignments: list[str] = []
        for key, value in values.items():
            db_key = (
                f"{key}_json"
                if key in {"benchmarks", "config", "command", "summary", "warnings", "errors"}
                else key
            )
            payload[db_key] = _json(value) if db_key.endswith("_json") else value
            assignments.append(f"{db_key} = :{db_key}")
        payload["execution_id"] = execution_id
        with self._connect() as connection:
            connection.execute(
                f"UPDATE ui_runs SET {', '.join(assignments)} WHERE execution_id = :execution_id",
                payload,
            )

    def add_artifacts(self, execution_id: str, artifacts: Iterable[dict[str, Any]]) -> None:
        with self._connect() as connection:
            for artifact in artifacts:
                connection.execute(
                    """
                    INSERT INTO ui_artifacts (execution_id, name, path, content_type, incomplete)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(execution_id, name) DO UPDATE SET
                        path=excluded.path,
                        content_type=excluded.content_type,
                        incomplete=excluded.incomplete
                    """,
                    (
                        execution_id,
                        artifact["name"],
                        str(artifact["path"]),
                        artifact.get("content_type", "application/octet-stream"),
                        1 if artifact.get("incomplete") else 0,
                    ),
                )

    def list_artifacts(self, execution_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM ui_artifacts WHERE execution_id = ? ORDER BY name",
                (execution_id,),
            ).fetchall()
        return [_decode(row) for row in rows]

    def get_artifact(self, execution_id: str, name: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM ui_artifacts WHERE execution_id = ? AND name = ?",
                (execution_id, name),
            ).fetchone()
        return _decode(row) if row else None

    def upsert_comment(
        self, comment_id: str, execution_id: str, body: str, now_ms: int
    ) -> dict[str, Any]:
        existing = self.latest_comment(execution_id)
        with self._connect() as connection:
            if existing:
                connection.execute(
                    """
                    UPDATE run_comments
                    SET body = ?, updated_at_ms = ?
                    WHERE comment_id = ?
                    """,
                    (body, now_ms, existing["comment_id"]),
                )
                comment_id = str(existing["comment_id"])
            else:
                connection.execute(
                    """
                    INSERT INTO run_comments (
                        comment_id, execution_id, body, created_at_ms, updated_at_ms
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (comment_id, execution_id, body, now_ms, now_ms),
                )
        comment = self.latest_comment(execution_id)
        assert comment is not None
        return comment

    def latest_comment(self, execution_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM run_comments
                WHERE execution_id = ? AND deleted_at_ms IS NULL
                ORDER BY updated_at_ms DESC
                LIMIT 1
                """,
                (execution_id,),
            ).fetchone()
        return _decode(row) if row else None

    def insert_series(self, values: dict[str, Any]) -> None:
        payload = dict(values)
        payload["columns_json"] = _json(payload.pop("columns"))
        payload["validation_json"] = _json(payload.pop("validation"))
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO run_series (
                    series_id, execution_id, name, unit, checksum, raw_path,
                    normalized_path, columns_json, validation_json, created_at_ms,
                    deleted_at_ms
                )
                VALUES (
                    :series_id, :execution_id, :name, :unit, :checksum, :raw_path,
                    :normalized_path, :columns_json, :validation_json, :created_at_ms,
                    :deleted_at_ms
                )
                """,
                payload,
            )

    def list_series(
        self, execution_id: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        where = "execution_id = ?"
        if not include_deleted:
            where += " AND deleted_at_ms IS NULL"
        with self._connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM run_series WHERE {where} ORDER BY created_at_ms",
                (execution_id,),
            ).fetchall()
        return [_decode(row) for row in rows]

    def get_series(self, series_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM run_series WHERE series_id = ?",
                (series_id,),
            ).fetchone()
        return _decode(row) if row else None

    def mark_series_deleted(self, series_id: str, deleted_at_ms: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE run_series SET deleted_at_ms = ? WHERE series_id = ?",
                (deleted_at_ms, series_id),
            )

    def insert_delete_intent(self, values: dict[str, Any]) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO delete_intents (
                    intent_id, execution_id, token_hash, expires_at_ms, used_at_ms
                )
                VALUES (:intent_id, :execution_id, :token_hash, :expires_at_ms, :used_at_ms)
                """,
                values,
            )

    def consume_delete_intent(self, execution_id: str, token_hash: str, now_ms: int) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM delete_intents
                WHERE execution_id = ? AND token_hash = ? AND used_at_ms IS NULL
                ORDER BY expires_at_ms DESC
                LIMIT 1
                """,
                (execution_id, token_hash),
            ).fetchone()
            if row is None or int(row["expires_at_ms"]) < now_ms:
                return False
            connection.execute(
                "UPDATE delete_intents SET used_at_ms = ? WHERE intent_id = ?",
                (now_ms, row["intent_id"]),
            )
            return True

    def active_count(self) -> int:
        placeholders = ",".join("?" for _ in ACTIVE_STATUSES)
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM ui_runs WHERE status IN ({placeholders})",
                tuple(ACTIVE_STATUSES),
            ).fetchone()
        return int(row["count"]) if row else 0


def _json(value: Any) -> str:
    return json.dumps(encode_json(value), sort_keys=True, separators=(",", ":"))


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    output = dict(row)
    for json_field, public_field in JSON_FIELDS.items():
        if json_field in output:
            raw = output.pop(json_field)
            output[public_field] = json.loads(raw) if raw else None
    return output

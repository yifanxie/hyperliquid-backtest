from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from hyperliquid_backtest.data.catalog import Catalog


class ResultService:
    def __init__(self, runtime_root: Path, catalog: Catalog | None = None) -> None:
        self.runtime_root = runtime_root
        self.catalog = catalog or Catalog(runtime_root / "catalog.sqlite3")

    def run_root(self, run_id: str) -> Path:
        return self.runtime_root / "runs" / run_id

    def read_summary(self, run_id: str) -> dict[str, Any]:
        with (self.run_root(run_id) / "summary.json").open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def read_manifest(self, run_id: str) -> dict[str, Any]:
        with (self.run_root(run_id) / "manifest.json").open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def artifact_path(self, run_id: str, name: str) -> Path:
        registered = {
            item["name"]: Path(item["path"]) for item in self.catalog.list_artifacts(run_id)
        }
        path = registered.get(name, self.run_root(run_id) / name)
        if not path.exists():
            raise FileNotFoundError(f"artifact not found: {name}")
        return path

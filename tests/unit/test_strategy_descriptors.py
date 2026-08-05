from __future__ import annotations

from hyperliquid_backtest.strategies.registry import default_registry


def test_default_registry_exposes_ui_strategy_definitions() -> None:
    registry = default_registry()

    definitions = {definition.name: definition for definition in registry.definitions(ui_only=True)}

    assert set(definitions) == {
        "buy_and_hold",
        "moving_average_cross",
        "pair_zscore",
        "numerai_crypto_weekly_top",
    }
    assert definitions["buy_and_hold"].parameter_schema["properties"]["side"]["default"] == "long"
    assert definitions["pair_zscore"].source_file_sha256
    assert definitions["numerai_crypto_weekly_top"].git_revision

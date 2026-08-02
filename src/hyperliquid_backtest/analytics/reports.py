from __future__ import annotations

from hyperliquid_backtest.engine.backtest import BacktestSummary


def terminal_summary(summary: BacktestSummary) -> str:
    return (
        f"{summary.run_id}: final_equity={summary.final_equity} "
        f"net_pnl={summary.net_pnl} return={summary.net_return} trades={summary.trades}"
    )

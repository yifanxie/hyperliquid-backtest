from __future__ import annotations

from decimal import Decimal

from hyperliquid_backtest.engine.backtest import EquityPoint


def max_drawdown(points: list[EquityPoint]) -> Decimal:
    peak: Decimal | None = None
    drawdown = Decimal("0")
    for point in points:
        if peak is None or point.equity > peak:
            peak = point.equity
        if peak and peak > 0:
            drawdown = max(drawdown, (peak - point.equity) / peak)
    return drawdown


def annualized_return(total_return: Decimal, periods: int, periods_per_year: int) -> Decimal:
    if periods <= 0:
        return Decimal("0")
    return (Decimal("1") + total_return) ** (Decimal(periods_per_year) / Decimal(periods)) - Decimal("1")

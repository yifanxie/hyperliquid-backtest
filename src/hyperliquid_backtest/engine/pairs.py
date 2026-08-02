from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class PairAttribution:
    group_id: str
    leg_instruments: tuple[str, str]
    gross_pnl: Decimal
    gross_fees: Decimal
    gross_funding: Decimal
    hedge_error: Decimal
    fill_policy: str


def hedge_error(first_notional: Decimal, second_notional: Decimal) -> Decimal:
    gross = abs(first_notional) + abs(second_notional)
    if gross == 0:
        return Decimal("0")
    return abs(abs(first_notional) - abs(second_notional)) / gross

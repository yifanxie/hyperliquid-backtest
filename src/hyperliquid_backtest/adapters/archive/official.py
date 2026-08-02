from __future__ import annotations


class OfficialArchiveAdapter:
    """Placeholder adapter boundary for requester-pays official archive data.

    The backtest engine consumes normalized candles, funding, and market context.
    Official archive integration can be added here without changing strategy,
    CLI, API, or accounting contracts.
    """

    def __init__(self, bucket: str = "hyperliquid-archive") -> None:
        self.bucket = bucket

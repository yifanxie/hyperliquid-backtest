from __future__ import annotations


class HyperliquidBacktestError(Exception):
    """Base exception for toolkit failures."""


class ConfigError(HyperliquidBacktestError):
    """Invalid user configuration."""


class DataQualityError(HyperliquidBacktestError):
    """Market data is missing, duplicated, stale, or internally inconsistent."""


class DomainError(HyperliquidBacktestError):
    """An impossible or invalid domain transition was requested."""


class StrategyError(HyperliquidBacktestError):
    """A strategy failed validation or execution."""


class AdapterError(HyperliquidBacktestError):
    """External adapter request failed."""

from __future__ import annotations

from hyperliquid_backtest.domain.instruments import MarketKind, Network, make_instrument_id


def perp_instrument_id(coin: str, network: Network = Network.MAINNET, dex: str = "default") -> str:
    return make_instrument_id(network, MarketKind.PERP, dex, coin)


def spot_instrument_id(pair_name: str, network: Network = Network.MAINNET, dex: str = "spot") -> str:
    return make_instrument_id(network, MarketKind.SPOT, dex, pair_name)


def coin_from_instrument_id(instrument_id: str) -> str:
    return instrument_id.split(":")[-1]

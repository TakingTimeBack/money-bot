"""Broker adapters: one small class per trading platform, all with the same methods."""
from brokers.base import BrokerAdapter, BrokerError  # noqa: F401


def make_adapter(key, settings, get_secret):
    """Build the adapter for a platform key ("etoro", "alpaca" or "ibkr")."""
    if key == "etoro":
        from brokers.etoro import EtoroAdapter
        return EtoroAdapter(settings, get_secret)
    if key == "alpaca":
        from brokers.alpaca import AlpacaAdapter
        return AlpacaAdapter(settings, get_secret)
    if key == "ibkr":
        from brokers.ibkr import IbkrAdapter
        return IbkrAdapter(settings, get_secret)
    raise ValueError(f"Unknown platform {key!r}")

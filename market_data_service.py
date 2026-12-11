"""Extension point for live market data not exposed by the current v0 scope."""

from __future__ import annotations

from typing import Sequence


class MarketDataUnavailableError(RuntimeError):
    """Explicitly signals that a requested market-data capability is unavailable."""


class MarketDataService:
    """Interface boundary for future quotes, statistics, and company details."""

    def get_quotes(self, tickers: Sequence[str]) -> dict[str, object]:
        """Fetch live quotes when a supported provider is configured."""
        raise MarketDataUnavailableError(
            "Live quotes are not implemented: the documented Trading 212 v0 metadata endpoint "
            "does not provide quote data."
        )

    def get_key_statistics(self, tickers: Sequence[str]) -> dict[str, object]:
        """Fetch fundamental statistics when a supported provider is configured."""
        raise MarketDataUnavailableError(
            "Key statistics are not implemented; add a provider behind MarketDataService."
        )

    def get_company_info(self, tickers: Sequence[str]) -> dict[str, object]:
        """Fetch company information when a supported provider is configured."""
        raise MarketDataUnavailableError(
            "Company information is not implemented; add a provider behind MarketDataService."
        )

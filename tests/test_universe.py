"""Focused tests for instrument classification and persistent selection state."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from database import UniverseDatabase
from t212_client import ApiResponse
from universe_service import (
    CooldownActiveError,
    UniverseService,
    classify_market,
    normalize_instrument,
)


class MarketClassificationTests(unittest.TestCase):
    def test_us_and_europe_suffixes_are_classified_without_guessing_exchange(self) -> None:
        self.assertEqual(
            classify_market("AAPL_US_EQ"),
            ("US", "US", "United States (exchange unspecified)"),
        )
        self.assertEqual(
            classify_market("VOW3_DE_EQ"),
            ("EUROPE", "DE", "Germany (exchange unspecified)"),
        )
        self.assertEqual(classify_market("UNKNOWN_XY_EQ"), ("OTHER", "XY", None))

    def test_missing_trade_quantity_stays_unavailable(self) -> None:
        instrument = normalize_instrument(
            {"ticker": "AAPL_US_EQ", "name": "Apple Inc.", "type": "STOCK"},
            "2026-01-01T00:00:00+00:00",
        )
        self.assertIsNotNone(instrument)
        assert instrument is not None
        self.assertIsNone(instrument.min_trade_quantity)
        self.assertEqual(instrument.region, "US")


class SelectionPersistenceTests(unittest.TestCase):
    def test_named_selection_is_replaced_and_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = UniverseDatabase(Path(temporary_directory) / "universe.db")
            database.save_selection("watch", ["AAPL_US_EQ", "MSFT_US_EQ", "AAPL_US_EQ"])
            self.assertEqual(
                database.load_selection("watch"),
                ["AAPL_US_EQ", "MSFT_US_EQ"],
            )
            database.save_selection("watch", ["NVDA_US_EQ"])
            self.assertEqual(database.load_selection("watch"), ["NVDA_US_EQ"])

    def test_api_reservation_persists_the_minimum_cooldown(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            database = UniverseDatabase(Path(temporary_directory) / "universe.db")
            self.assertEqual(database.reserve_api_request("demo", "instruments", 50), 0)
            self.assertGreater(database.cooldown_remaining("demo", "instruments"), 45)
            self.assertGreater(
                database.reserve_api_request("demo", "instruments", 50),
                45,
            )

    def test_zero_remaining_header_extends_cooldown_to_server_reset(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as temporary_directory:
            database = UniverseDatabase(Path(temporary_directory) / "universe.db")
            database.record_rate_limit_headers(
                "demo",
                "instruments",
                {
                    "x-ratelimit-remaining": "0",
                    "x-ratelimit-reset": str(time.time() + 100),
                },
                50,
            )
            self.assertGreater(database.cooldown_remaining("demo", "instruments"), 90)


class UniverseRefreshTests(unittest.TestCase):
    def test_refresh_persists_api_records_and_enforces_cooldown(self) -> None:
        class FakeClient:
            def get_instruments(self) -> ApiResponse:
                return ApiResponse(
                    payload=[
                        {
                            "ticker": "AAPL_US_EQ",
                            "name": "Apple Inc.",
                            "currencyCode": "USD",
                            "type": "STOCK",
                            "maxOpenQuantity": 500,
                        }
                    ],
                    headers={"x-ratelimit-remaining": "0"},
                )

        with tempfile.TemporaryDirectory() as temporary_directory:
            database = UniverseDatabase(Path(temporary_directory) / "universe.db")
            service = UniverseService(
                database,
                FakeClient(),
                environment="demo",
            )
            self.assertEqual(service.refresh(), 1)
            cached = database.query_instruments(region="US")
            self.assertEqual([item.ticker for item in cached], ["AAPL_US_EQ"])
            self.assertEqual(database.get_metadata("instrument_count"), "1")
            with self.assertRaises(CooldownActiveError):
                service.refresh()


if __name__ == "__main__":
    unittest.main()

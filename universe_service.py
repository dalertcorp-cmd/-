"""Instrument normalization, rate-limited refresh, and cache exports."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Protocol

from database import Instrument, UniverseDatabase
from t212_client import INSTRUMENTS_PATH, ApiResponse, Trading212APIError

logger = logging.getLogger(__name__)

EUROPE_MARKETS = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "CH": "Switzerland",
    "CZ": "Czechia",
    "CY": "Cyprus",
    "DE": "Germany",
    "DK": "Denmark",
    "EE": "Estonia",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "GB": "United Kingdom",
    "GR": "Greece",
    "HR": "Croatia",
    "HU": "Hungary",
    "IE": "Ireland",
    "IS": "Iceland",
    "IT": "Italy",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "LV": "Latvia",
    "MT": "Malta",
    "NL": "Netherlands",
    "NO": "Norway",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SE": "Sweden",
    "SI": "Slovenia",
    "SK": "Slovakia",
}


class CooldownActiveError(RuntimeError):
    """Raised when a local API request is still in its persisted cooldown."""

    def __init__(self, seconds_remaining: float) -> None:
        self.seconds_remaining = seconds_remaining
        super().__init__(f"Instrument metadata is cooling down for {seconds_remaining:.0f} seconds.")


class InstrumentClient(Protocol):
    """Minimal client contract consumed by the universe service."""

    def get_instruments(self) -> ApiResponse:
        """Return the raw instrument payload and its rate-limit headers."""
        ...


def classify_market(ticker: str) -> tuple[str, str | None, str | None]:
    """Classify region from Trading 212 ticker suffixes without guessing an exchange."""
    parts = ticker.upper().split("_")
    market_code = parts[-2] if len(parts) >= 3 and parts[-1] in {"EQ", "ETF"} else None
    if market_code == "US":
        return "US", market_code, "United States (exchange unspecified)"
    if market_code in EUROPE_MARKETS:
        country = EUROPE_MARKETS[market_code]
        return "EUROPE", market_code, f"{country} (exchange unspecified)"
    return "OTHER", market_code, None


def normalize_instrument(raw: dict[str, Any], updated_at: str) -> Instrument | None:
    """Convert one API record into the normalized database model."""
    ticker_value = raw.get("ticker")
    if not isinstance(ticker_value, str) or not ticker_value.strip():
        return None
    ticker = ticker_value.strip()
    region, market_code, exchange = classify_market(ticker)

    def optional_float(value: object) -> float | None:
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    schedule = raw.get("workingScheduleId")
    try:
        schedule_id = int(schedule) if schedule is not None else None
    except (TypeError, ValueError):
        schedule_id = None

    return Instrument(
        ticker=ticker,
        name=str(raw.get("name") or raw.get("shortName") or ticker),
        isin=str(raw["isin"]) if raw.get("isin") is not None else None,
        currency_code=str(raw["currencyCode"]) if raw.get("currencyCode") is not None else None,
        type=str(raw.get("type") or "UNKNOWN").upper(),
        region=region,
        market_code=market_code,
        exchange=exchange,
        min_trade_quantity=None,
        max_open_quantity=optional_float(raw.get("maxOpenQuantity")),
        working_schedule_id=schedule_id,
        added_on=str(raw["addedOn"]) if raw.get("addedOn") is not None else None,
        short_name=str(raw["shortName"]) if raw.get("shortName") is not None else None,
        last_updated=updated_at,
    )


def _instrument_records(payload: Any) -> list[dict[str, Any]]:
    """Accept the documented array payload and common wrapped collection forms."""
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict) and isinstance(payload.get("items"), list):
        records = payload["items"]
    else:
        raise Trading212APIError("Trading 212 returned an unexpected instruments payload.")
    if not all(isinstance(item, dict) for item in records):
        raise Trading212APIError("Trading 212 returned an invalid instrument record.")
    return records


class UniverseService:
    """Coordinates API cooldowns, normalization, storage, and cache status."""

    def __init__(
        self,
        database: UniverseDatabase,
        client: InstrumentClient | None,
        *,
        environment: str,
        cooldown_seconds: int = 50,
    ) -> None:
        self.database = database
        self.client = client
        self.environment = environment
        self.cooldown_seconds = cooldown_seconds

    def cooldown_remaining(self) -> float:
        """Return current persisted cooldown for instrument metadata."""
        return self.database.cooldown_remaining(self.environment, INSTRUMENTS_PATH)

    def refresh(self) -> int:
        """Fetch and persist the full accessible instrument universe."""
        if self.client is None:
            raise Trading212APIError("Configure T212_API_KEY and T212_API_SECRET before refreshing.")
        remaining = self.database.reserve_api_request(
            self.environment, INSTRUMENTS_PATH, self.cooldown_seconds
        )
        if remaining > 0:
            raise CooldownActiveError(remaining)

        try:
            response: ApiResponse = self.client.get_instruments()
        except Trading212APIError as exc:
            if exc.headers:
                self.database.record_rate_limit_headers(
                    self.environment,
                    INSTRUMENTS_PATH,
                    exc.headers,
                    self.cooldown_seconds,
                )
            raise

        self.database.record_rate_limit_headers(
            self.environment,
            INSTRUMENTS_PATH,
            response.headers,
            self.cooldown_seconds,
        )
        records = _instrument_records(response.payload)
        updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        instruments = [
            instrument
            for record in records
            if (instrument := normalize_instrument(record, updated_at)) is not None
        ]
        matching_records = [
            record
            for record in records
            if isinstance(record.get("ticker"), str) and record.get("ticker", "").strip()
        ]
        self.database.upsert_instruments(instruments, matching_records)
        self.database.set_metadata("last_universe_refresh", updated_at)
        self.database.set_metadata("instrument_count", str(len(instruments)))
        logger.info("Cached %d Trading 212 instruments", len(instruments))
        return len(instruments)

    def is_cache_stale(self, ttl_hours: int) -> bool:
        """Whether the cache has never been fetched or exceeds its configured TTL."""
        value = self.database.get_metadata("last_universe_refresh")
        if not value:
            return True
        try:
            refreshed = datetime.fromisoformat(value)
        except ValueError:
            return True
        age_seconds = (datetime.now(timezone.utc) - refreshed).total_seconds()
        return age_seconds >= ttl_hours * 3600

    def export_json(self) -> bytes:
        """Serialize the full locally cached universe as UTF-8 JSON."""
        records = [instrument.as_dict() for instrument in self.database.query_instruments()]
        return json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8")

    @staticmethod
    def cooldown_label(seconds: float) -> str:
        """Format a cooldown for compact UI display."""
        total_seconds = max(0, int(seconds + 0.999))
        minutes, remaining_seconds = divmod(total_seconds, 60)
        return f"{minutes}m {remaining_seconds}s" if minutes else f"{remaining_seconds}s"

"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

API_BASE_URLS = {
    "live": "https://live.trading212.com/api/v0",
    "demo": "https://demo.trading212.com/api/v0",
}


@dataclass(frozen=True)
class Settings:
    """Validated runtime settings."""

    api_key: str | None
    api_secret: str | None
    environment: str
    database_path: Path
    universe_ttl_hours: int
    instrument_cooldown_seconds: int = 50

    @property
    def base_url(self) -> str:
        """Return the Trading 212 API base URL for the selected environment."""
        return API_BASE_URLS[self.environment]

    @property
    def has_api_credentials(self) -> bool:
        """Whether both API credentials are configured."""
        return bool(self.api_key and self.api_secret)


def load_settings() -> Settings:
    """Load .env values and return validated application settings."""
    load_dotenv()

    environment = os.getenv("T212_ENVIRONMENT", "demo").strip().lower()
    if environment not in API_BASE_URLS:
        raise ValueError("T212_ENVIRONMENT must be either 'live' or 'demo'.")

    try:
        ttl_hours = int(os.getenv("UNIVERSE_TTL_HOURS", "24"))
        cooldown_seconds = int(os.getenv("INSTRUMENT_COOLDOWN_SECONDS", "50"))
    except ValueError as exc:
        raise ValueError("TTL and cooldown settings must be whole numbers.") from exc
    if ttl_hours < 0 or cooldown_seconds < 50:
        raise ValueError(
            "TTL must be non-negative and instrument cooldown cannot be shorter than 50 seconds."
        )

    database_path = Path(os.getenv("DATABASE_PATH", "data/quant_universe.db"))
    return Settings(
        api_key=os.getenv("T212_API_KEY") or None,
        api_secret=os.getenv("T212_API_SECRET") or None,
        environment=environment,
        database_path=database_path,
        universe_ttl_hours=ttl_hours,
        instrument_cooldown_seconds=cooldown_seconds,
    )

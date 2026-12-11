"""SQLite persistence for the instrument cache and saved selections."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator, Sequence


@dataclass(frozen=True)
class Instrument:
    """Normalized instrument fields, with unavailable API values left null."""

    ticker: str
    name: str
    isin: str | None
    currency_code: str | None
    type: str
    region: str
    market_code: str | None
    exchange: str | None
    min_trade_quantity: float | None
    max_open_quantity: float | None
    working_schedule_id: int | None
    added_on: str | None
    short_name: str | None
    last_updated: str

    def as_dict(self) -> dict[str, object]:
        """Return a plain dictionary for UI tables and JSON exports."""
        return asdict(self)


class UniverseDatabase:
    """Owns database schema creation and persistence operations."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a connection with foreign-key checks enabled."""
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        """Create or upgrade the MVP schema."""
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS instruments (
                    ticker TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    isin TEXT,
                    currency_code TEXT,
                    type TEXT NOT NULL,
                    region TEXT NOT NULL,
                    market_code TEXT,
                    exchange TEXT,
                    min_trade_quantity REAL,
                    max_open_quantity REAL,
                    working_schedule_id INTEGER,
                    added_on TEXT,
                    short_name TEXT,
                    last_updated TEXT NOT NULL,
                    raw_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_instruments_region ON instruments(region);
                CREATE INDEX IF NOT EXISTS idx_instruments_type ON instruments(type);
                CREATE INDEX IF NOT EXISTS idx_instruments_market ON instruments(market_code);
                CREATE INDEX IF NOT EXISTS idx_instruments_currency ON instruments(currency_code);
                CREATE TABLE IF NOT EXISTS selected_universe (
                    selection_name TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    selected_at TEXT NOT NULL,
                    PRIMARY KEY (selection_name, ticker)
                );
                CREATE TABLE IF NOT EXISTS api_request_state (
                    environment TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    next_allowed_at REAL NOT NULL,
                    remaining INTEGER,
                    reset_at REAL,
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (environment, endpoint)
                );
                CREATE TABLE IF NOT EXISTS universe_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def upsert_instruments(
        self,
        instruments: Sequence[Instrument],
        raw_records: Sequence[dict[str, object]],
    ) -> None:
        """Insert or update instruments atomically."""
        if len(instruments) != len(raw_records):
            raise ValueError("Instrument and raw-record collections must have matching lengths.")
        rows = []
        for instrument, raw_record in zip(instruments, raw_records):
            values = instrument.as_dict()
            rows.append(
                (
                    values["ticker"],
                    values["name"],
                    values["isin"],
                    values["currency_code"],
                    values["type"],
                    values["region"],
                    values["market_code"],
                    values["exchange"],
                    values["min_trade_quantity"],
                    values["max_open_quantity"],
                    values["working_schedule_id"],
                    values["added_on"],
                    values["short_name"],
                    values["last_updated"],
                    json.dumps(raw_record, ensure_ascii=False, sort_keys=True),
                )
            )
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT INTO instruments (
                    ticker, name, isin, currency_code, type, region, market_code,
                    exchange, min_trade_quantity, max_open_quantity,
                    working_schedule_id, added_on, short_name, last_updated, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(ticker) DO UPDATE SET
                    name=excluded.name,
                    isin=excluded.isin,
                    currency_code=excluded.currency_code,
                    type=excluded.type,
                    region=excluded.region,
                    market_code=excluded.market_code,
                    exchange=excluded.exchange,
                    min_trade_quantity=excluded.min_trade_quantity,
                    max_open_quantity=excluded.max_open_quantity,
                    working_schedule_id=excluded.working_schedule_id,
                    added_on=excluded.added_on,
                    short_name=excluded.short_name,
                    last_updated=excluded.last_updated,
                    raw_json=excluded.raw_json
                """,
                rows,
            )

    def query_instruments(
        self,
        *,
        region: str = "ALL",
        instrument_type: str = "ALL",
        market_code: str = "ALL",
        currency_code: str = "ALL",
        search: str = "",
    ) -> list[Instrument]:
        """Return cached instruments matching the requested UI filters."""
        clauses: list[str] = []
        parameters: list[object] = []
        if region != "ALL":
            clauses.append("region = ?")
            parameters.append(region)
        if instrument_type != "ALL":
            clauses.append("type = ?")
            parameters.append(instrument_type)
        if market_code != "ALL":
            clauses.append("market_code = ?")
            parameters.append(market_code)
        if currency_code != "ALL":
            clauses.append("currency_code = ?")
            parameters.append(currency_code)
        if search.strip():
            clauses.append("(ticker LIKE ? OR name LIKE ? OR isin LIKE ?)")
            term = f"%{search.strip()}%"
            parameters.extend([term, term, term])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT ticker, name, isin, currency_code, type, region, market_code,
                       exchange, min_trade_quantity, max_open_quantity,
                       working_schedule_id, added_on, short_name, last_updated
                FROM instruments {where}
                ORDER BY ticker
                """,
                parameters,
            ).fetchall()
        return [Instrument(**dict(row)) for row in rows]

    def get_filter_values(self, column: str) -> list[str]:
        """Return distinct values for supported selector filters."""
        if column not in {"market_code", "currency_code"}:
            raise ValueError(f"Unsupported filter column: {column}")
        with self.connect() as connection:
            rows = connection.execute(
                f"SELECT DISTINCT {column} FROM instruments "
                f"WHERE {column} IS NOT NULL AND {column} != '' ORDER BY {column}"
            ).fetchall()
        return [str(row[0]) for row in rows]

    def save_selection(self, name: str, tickers: Sequence[str]) -> None:
        """Replace a named selection with the supplied ticker set."""
        normalized_name = name.strip()
        if not normalized_name:
            raise ValueError("Selection name cannot be empty.")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM selected_universe WHERE selection_name = ?",
                (normalized_name,),
            )
            connection.executemany(
                "INSERT INTO selected_universe (selection_name, ticker, selected_at) VALUES (?, ?, ?)",
                [(normalized_name, ticker, now) for ticker in sorted(set(tickers))],
            )

    def list_selections(self) -> list[str]:
        """Return saved selection names in alphabetical order."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT DISTINCT selection_name FROM selected_universe ORDER BY selection_name"
            ).fetchall()
        return [str(row[0]) for row in rows]

    def load_selection(self, name: str) -> list[str]:
        """Return tickers stored under a named selection."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT ticker FROM selected_universe WHERE selection_name = ? ORDER BY ticker",
                (name,),
            ).fetchall()
        return [str(row[0]) for row in rows]

    def reserve_api_request(
        self,
        environment: str,
        endpoint: str,
        minimum_interval_seconds: int,
    ) -> float:
        """Atomically reserve a request slot, returning remaining cooldown seconds."""
        now = time.time()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT next_allowed_at FROM api_request_state WHERE environment = ? AND endpoint = ?",
                (environment, endpoint),
            ).fetchone()
            remaining = max(0.0, float(row[0]) - now) if row else 0.0
            if remaining > 0:
                return remaining
            connection.execute(
                """
                INSERT INTO api_request_state
                    (environment, endpoint, next_allowed_at, remaining, reset_at, updated_at)
                VALUES (?, ?, ?, NULL, NULL, ?)
                ON CONFLICT(environment, endpoint) DO UPDATE SET
                    next_allowed_at=excluded.next_allowed_at,
                    updated_at=excluded.updated_at
                """,
                (environment, endpoint, now + minimum_interval_seconds, now),
            )
        return 0.0

    def record_rate_limit_headers(
        self,
        environment: str,
        endpoint: str,
        headers: dict[str, str],
        minimum_interval_seconds: int,
    ) -> None:
        """Extend the locally persisted cooldown using server response headers."""
        now = time.time()
        reset_at = _parse_timestamp(headers.get("x-ratelimit-reset"))
        retry_after = _parse_retry_after(headers.get("retry-after"), now)
        try:
            remaining = int(headers["x-ratelimit-remaining"]) if "x-ratelimit-remaining" in headers else None
        except ValueError:
            remaining = None

        next_allowed_at = now + minimum_interval_seconds
        if retry_after is not None:
            next_allowed_at = max(next_allowed_at, retry_after)
        if remaining == 0 and reset_at is not None:
            next_allowed_at = max(next_allowed_at, reset_at)

        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO api_request_state
                    (environment, endpoint, next_allowed_at, remaining, reset_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(environment, endpoint) DO UPDATE SET
                    next_allowed_at=MAX(api_request_state.next_allowed_at, excluded.next_allowed_at),
                    remaining=excluded.remaining,
                    reset_at=excluded.reset_at,
                    updated_at=excluded.updated_at
                """,
                (environment, endpoint, next_allowed_at, remaining, reset_at, now),
            )

    def cooldown_remaining(self, environment: str, endpoint: str) -> float:
        """Return the seconds until this endpoint can next be requested."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT next_allowed_at FROM api_request_state WHERE environment = ? AND endpoint = ?",
                (environment, endpoint),
            ).fetchone()
        return max(0.0, float(row[0]) - time.time()) if row else 0.0

    def set_metadata(self, key: str, value: str) -> None:
        """Set a universe metadata value."""
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO universe_metadata (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_metadata(self, key: str) -> str | None:
        """Read a universe metadata value."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT value FROM universe_metadata WHERE key = ?", (key,)
            ).fetchone()
        return str(row[0]) if row else None


def _parse_timestamp(value: str | None) -> float | None:
    """Parse a Unix timestamp header when the server provides one."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_retry_after(value: str | None, now: float) -> float | None:
    """Parse Retry-After as a delay in seconds or an HTTP date."""
    if not value:
        return None
    try:
        return now + max(0.0, float(value))
    except ValueError:
        from email.utils import parsedate_to_datetime

        try:
            return parsedate_to_datetime(value).timestamp()
        except (TypeError, ValueError, OverflowError):
            return None

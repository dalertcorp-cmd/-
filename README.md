# Trading 212 Quant Universe

A local Streamlit MVP for caching Trading 212 instrument metadata in SQLite,
browsing US and European stocks/ETFs, and saving named ticker selections.

## Requirements

- Python 3.10+
- A Trading 212 Invest or Stocks ISA API key with metadata access to refresh
  the instrument list. Cached browsing and selection work without credentials.

## Setup

From this directory in the VS Code terminal:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Set `T212_API_KEY` and `T212_API_SECRET` in `.env`. The default
`T212_ENVIRONMENT=demo` uses `https://demo.trading212.com/api/v0`; use
`live` only when you intend to access the live account.

## Run

```powershell
streamlit run app.py
```

The SQLite database is created at `data/quant_universe.db` by default. Change
`DATABASE_PATH` to use another local location. `UNIVERSE_TTL_HOURS` controls
the stale-cache warning; use the **Refresh Universe from API** button to
manually refresh. The service persists cooldown state in SQLite and honors the
documented **1 request / 50 seconds** instrument endpoint limit, response reset
headers, and `Retry-After`. `INSTRUMENT_COOLDOWN_SECONDS` can lengthen (but
cannot shorten) the documented 50-second minimum. Trading 212 applies limits
per account across API keys/devices; this local database cannot coordinate
other API clients, so server reset headers and 429 responses are also honored.

## Selection workflow

Filter by region, instrument type, market-code suffix, currency, and ticker,
company, or ISIN. Tick the rows or use **Select filtered** / **Deselect
filtered**, then save or load a named selection. **Export cached JSON** exports
the full local instrument cache.

## Data notes and scope

- API authentication uses HTTP Basic Auth with the API key as username and
  secret as password. Keep `.env` private; it is excluded by `.gitignore`.
- The instrument endpoint returns `ticker`, `name`, `isin`, `currencyCode`,
  `type`, `maxOpenQuantity`, `workingScheduleId`, and related metadata.
- Region and country market labels are inferred from ticker suffixes, not
  asserted as authoritative exchange names. The endpoint does not return
  direct exchange names or `min_trade_quantity`; those fields are left
  unavailable instead of guessed.
- Exact S&P 500 / NASDAQ-100 or other index membership is not included in the
  raw instrument endpoint.
- Quotes, fundamentals, and company info are isolated behind
  `market_data_service.py` for future provider integration.

## Tests

Run the focused standard-library tests:

```powershell
python -m unittest discover -s tests -v
```

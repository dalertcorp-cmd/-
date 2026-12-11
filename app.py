"""Streamlit UI for browsing and saving a Trading 212 instrument universe."""

from __future__ import annotations

import logging
import sqlite3

import pandas as pd
import streamlit as st

from config import load_settings
from database import UniverseDatabase
from t212_client import Trading212APIError, Trading212Client
from universe_service import CooldownActiveError, UniverseService

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

st.set_page_config(page_title="Trading 212 Quant Universe", layout="wide")
st.title("Trading 212 Quant Universe")
st.caption("Local instrument cache and watchlist selector - Phase 1 MVP")

try:
    settings = load_settings()
except ValueError as exc:
    st.error(str(exc))
    st.stop()

database = UniverseDatabase(settings.database_path)
client = None
if settings.has_api_credentials:
    client = Trading212Client(
        settings.base_url,
        settings.api_key or "",
        settings.api_secret or "",
    )
service = UniverseService(
    database,
    client,
    environment=settings.environment,
    cooldown_seconds=settings.instrument_cooldown_seconds,
)

last_refresh = database.get_metadata("last_universe_refresh")
instrument_count = database.get_metadata("instrument_count")
cooldown = service.cooldown_remaining()
left, middle, right = st.columns(3)
left.metric("Cached instruments", instrument_count or "0")
middle.metric("Last refreshed (UTC)", last_refresh or "Never")
right.metric("API environment", settings.environment.upper())

if not settings.has_api_credentials:
    st.info("Set T212_API_KEY and T212_API_SECRET in .env to refresh. Cached data remains available.")
if settings.has_api_credentials and service.is_cache_stale(settings.universe_ttl_hours):
    st.warning("The local universe cache is empty or past its configured TTL.")
if cooldown > 0:
    st.info(f"Instrument metadata cooldown: {service.cooldown_label(cooldown)} remaining.")

refresh_col, export_col, _ = st.columns([1, 1, 4])
with refresh_col:
    refresh_clicked = st.button(
        "Refresh Universe from API",
        disabled=not settings.has_api_credentials or cooldown > 0,
        use_container_width=True,
    )
with export_col:
    st.download_button(
        "Export cached JSON",
        data=service.export_json(),
        file_name="trading212_universe.json",
        mime="application/json",
        use_container_width=True,
    )
if refresh_clicked:
    try:
        with st.spinner("Fetching instrument metadata..."):
            count = service.refresh()
        st.success(f"Cached {count:,} instruments.")
        st.rerun()
    except CooldownActiveError as exc:
        st.info(str(exc))
    except Trading212APIError as exc:
        st.error(str(exc))
    except sqlite3.Error:
        logger.exception("Unexpected universe refresh failure")
        st.error("Universe refresh failed unexpectedly. See the application log for details.")

st.divider()
st.subheader("Browse and select instruments")
saved_names = database.list_selections()
load_col, load_button_col, _ = st.columns([2, 1, 5])
with load_col:
    selected_saved_name = st.selectbox(
        "Load saved selection",
        options=[""] + saved_names,
        format_func=lambda value: value or "Choose a saved selection",
    )
with load_button_col:
    st.write("")
    if st.button("Load selection", disabled=not selected_saved_name):
        st.session_state["selected_tickers"] = set(database.load_selection(selected_saved_name))
        st.session_state["selector_revision"] = st.session_state.get("selector_revision", 0) + 1
        st.rerun()

if "selected_tickers" not in st.session_state:
    st.session_state["selected_tickers"] = set()

filter_col1, filter_col2, filter_col3, filter_col4, filter_col5 = st.columns(
    [1, 1, 1, 1, 2]
)
with filter_col1:
    region_filter = st.selectbox("Region", ["ALL", "US", "EUROPE"], format_func=lambda value: {
        "ALL": "All",
        "US": "US",
        "EUROPE": "Europe",
    }[value])
with filter_col2:
    type_filter = st.selectbox("Type", ["ALL", "STOCK", "ETF"], format_func=lambda value: {
        "ALL": "All",
        "STOCK": "STOCK",
        "ETF": "ETF",
    }[value])
markets = ["ALL"] + database.get_filter_values("market_code")
currencies = ["ALL"] + database.get_filter_values("currency_code")
with filter_col3:
    market_filter = st.selectbox("Market (inferred)", markets)
with filter_col4:
    currency_filter = st.selectbox("Currency", currencies)
with filter_col5:
    search_term = st.text_input("Search ticker, company, or ISIN")

results = database.query_instruments(
    region=region_filter,
    instrument_type=type_filter,
    market_code=market_filter,
    currency_code=currency_filter,
    search=search_term,
)
st.caption(f"{len(results):,} matching instruments")
visible_tickers = {instrument.ticker for instrument in results}
bulk_col1, bulk_col2, _ = st.columns([1, 1, 6])
with bulk_col1:
    if st.button("Select filtered", disabled=not results):
        st.session_state["selected_tickers"].update(visible_tickers)
        st.session_state["selector_revision"] = st.session_state.get("selector_revision", 0) + 1
        st.rerun()
with bulk_col2:
    if st.button("Deselect filtered", disabled=not results):
        st.session_state["selected_tickers"].difference_update(visible_tickers)
        st.session_state["selector_revision"] = st.session_state.get("selector_revision", 0) + 1
        st.rerun()

table_records = []
for instrument in results:
    table_records.append(
        {
            "Selected": instrument.ticker in st.session_state["selected_tickers"],
            "Ticker": instrument.ticker,
            "Name": instrument.name,
            "ISIN": instrument.isin or "",
            "Type": instrument.type,
            "Region": instrument.region,
            "Market": instrument.exchange or "Unclassified",
            "Currency": instrument.currency_code or "",
            "Min trade qty": instrument.min_trade_quantity,
            "Max open qty": instrument.max_open_quantity,
        }
    )
if table_records:
    selector_revision = st.session_state.get("selector_revision", 0)
    edited = st.data_editor(
        pd.DataFrame(table_records),
        hide_index=True,
        use_container_width=True,
        key=(
            f"instrument_selector_{selector_revision}_"
            f"{region_filter}_{type_filter}_{market_filter}_{currency_filter}_{search_term}"
        ),
        disabled=["Ticker", "Name", "ISIN", "Type", "Region", "Market", "Currency",
                  "Min trade qty", "Max open qty"],
        column_config={
            "Selected": st.column_config.CheckboxColumn("Selected"),
            "Ticker": st.column_config.TextColumn("Ticker"),
            "Name": st.column_config.TextColumn("Company / fund"),
        },
    )
    for row in edited[["Selected", "Ticker"]].itertuples(index=False, name=None):
        is_selected, ticker = row
        if is_selected:
            st.session_state["selected_tickers"].add(ticker)
        else:
            st.session_state["selected_tickers"].discard(ticker)
else:
    st.info("No cached instruments match these filters. Refresh the universe after configuring credentials.")

st.divider()
st.subheader("Selected universe")
selected_tickers = set(st.session_state["selected_tickers"])
selected_rows = database.query_instruments()
selected_instruments = [
    instrument for instrument in selected_rows if instrument.ticker in selected_tickers
]
st.caption(f"{len(selected_tickers):,} selected tickers")
if selected_instruments:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Ticker": item.ticker,
                    "Name": item.name,
                    "ISIN": item.isin or "",
                    "Type": item.type,
                    "Region": item.region,
                    "Market": item.exchange or "Unclassified",
                    "Currency": item.currency_code or "",
                }
                for item in selected_instruments
            ]
        ),
        hide_index=True,
        use_container_width=True,
    )

save_col, save_button_col, _ = st.columns([2, 1, 5])
with save_col:
    selection_name = st.text_input("Save as", placeholder="eu_us_watch")
with save_button_col:
    st.write("")
    if st.button(
        "Save selection",
        disabled=not selection_name.strip() or not selected_tickers,
    ):
        try:
            database.save_selection(selection_name, sorted(selected_tickers))
            st.success(f"Saved '{selection_name.strip()}'.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))

with st.expander("Data coverage and limitations"):
    st.markdown(
        """
        - Instrument metadata comes from `GET /equity/metadata/instruments`; the API documents a **1 request / 50 seconds** limit.
        - Cooldown and response rate-limit headers are stored in SQLite so reruns/restarts do not immediately repeat a request.
        - US/European classification is inferred from ticker suffixes. The raw instrument endpoint does not expose a direct exchange name; displayed market names therefore say "exchange unspecified."
        - Minimum trade quantity is not present in the documented instrument response and remains blank. Maximum open quantity is included when returned.
        - The raw endpoint does not provide S&P 500, NASDAQ-100, or other index membership. Index constituents require a separate data source.
        - Live quotes, fundamentals, and company details are extension points in `market_data_service.py`, not silently substituted data.
        """
    )

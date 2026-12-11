"""Stage 1: download raw data and cache it under data/raw.

Raw files keep the timestamps exactly as the source returns them.
Conversion to UTC happens in the clean stage.
"""

import io
import os
import time
import zipfile

import pandas as pd
import requests
import yfinance as yf
from dotenv import load_dotenv
from entsoe import EntsoePandasClient
from entsoe.exceptions import NoMatchingDataError

from carbon.utils import Substep, console, path_from_config, project_root

# ENTSO-E returns local time for each zone; we ask in the zone's own time zone.
ZONE_TIMEZONES = {
    "DE_LU": "Europe/Berlin",
    "ES": "Europe/Madrid",
    "PL": "Europe/Warsaw",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def entsoe_client() -> EntsoePandasClient:
    load_dotenv(project_root() / ".env")
    token = os.getenv("ENTSOE_API_KEY", "").strip()
    if not token:
        raise SystemExit("ENTSOE_API_KEY missing in .env")
    # Without a timeout a dropped connection hangs forever (DE_LU 2026 did).
    return EntsoePandasClient(api_key=token, timeout=180, retry_count=3, retry_delay=20)


def years_in_period(config: dict) -> list[int]:
    start = pd.Timestamp(config["period"]["start"])
    end = pd.Timestamp(config["period"]["end"])
    return list(range(start.year, end.year + 1))


def year_window(config: dict, year: int, timezone: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    """Start and end of one yearly chunk, clipped to the project period."""
    period_start = pd.Timestamp(config["period"]["start"], tz=timezone)
    period_end = pd.Timestamp(config["period"]["end"], tz=timezone) + pd.Timedelta(days=1)
    start = max(pd.Timestamp(f"{year}-01-01", tz=timezone), period_start)
    end = min(pd.Timestamp(f"{year + 1}-01-01", tz=timezone), period_end)
    return start, end


def save_series(series: pd.Series | pd.DataFrame, path) -> int:
    frame = series.to_frame(name="value") if isinstance(series, pd.Series) else series
    frame.index.name = "timestamp"
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)
    return len(frame)


def query_with_retries(query, client, zone, start, end, attempts: int = 4):
    """ENTSO-E sometimes answers very slowly. Retry slow or dropped requests.

    Under load the server can also send a one-off 400 for a valid query,
    so HTTP errors are retried too.
    """
    for attempt in range(1, attempts + 1):
        try:
            return query(client, zone, start, end)
        except (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
            requests.exceptions.HTTPError,
        ):
            if attempt == attempts:
                raise
            wait = 30 * attempt
            console.print(f"  request failed, retry {attempt} of {attempts - 1} in {wait}s")
            time.sleep(wait)


def download_yearly(config: dict, force: bool, name: str, query, zones=None) -> dict:
    """Download one ENTSO-E series per zone and year, skipping cached years.

    query(client, zone, start, end) returns a pandas Series or DataFrame.
    """
    client = entsoe_client()
    out_folder = path_from_config(config, "raw") / "entsoe" / name

    downloaded, skipped, missing = 0, 0, []
    rows_per_zone = {}

    zones = zones or config["countries"]
    for zone in zones:
        # Neighbours are not in ZONE_TIMEZONES; CET is fine for the request window.
        timezone = ZONE_TIMEZONES.get(zone, "Europe/Brussels")
        rows_per_zone[zone] = 0

        for year in years_in_period(config):
            path = out_folder / f"{zone}_{year}.parquet"

            if path.exists() and not force:
                rows_per_zone[zone] += len(pd.read_parquet(path))
                skipped += 1
                continue

            start, end = year_window(config, year, timezone)
            console.print(f"  {name} {zone} {year} ...")
            try:
                data = query_with_retries(query, client, zone, start, end)
            except NoMatchingDataError:
                missing.append(f"{zone} {year}")
                continue

            rows_per_zone[zone] += save_series(data, path)
            downloaded += 1

    numbers = {f"rows {zone}": f"{rows:,}" for zone, rows in rows_per_zone.items()}
    numbers["files downloaded / already cached"] = f"{downloaded} / {skipped}"
    if missing:
        numbers["no data"] = ", ".join(missing)

    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<zone>_<year>.parquet"],
        "numbers": numbers,
    }


# ---------------------------------------------------------------------------
# Sub-steps
# ---------------------------------------------------------------------------

def download_prices(config: dict, force: bool) -> dict:
    def query(client, zone, start, end):
        return client.query_day_ahead_prices(zone, start=start, end=end)

    return download_yearly(config, force, "prices", query)


def download_load_forecast(config: dict, force: bool) -> dict:
    # Day-ahead total load forecast (process type A01), published before bidding.
    def query(client, zone, start, end):
        return client.query_load_forecast(zone, start=start, end=end, process_type="A01")

    return download_yearly(config, force, "load_forecast", query)


def download_wind_solar_forecast(config: dict, force: bool) -> dict:
    # Day-ahead forecasts for solar, wind onshore and wind offshore (one column each).
    def query(client, zone, start, end):
        return client.query_wind_and_solar_forecast(zone, start=start, end=end, psr_type=None)

    return download_yearly(config, force, "wind_solar_forecast", query)


def flatten_generation_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Generation can come with two column levels: (type, Actual Aggregated / Actual Consumption).

    Keep one flat name per column, e.g. "Hydro Pumped Storage" and
    "Hydro Pumped Storage (consumption)".
    """
    if not isinstance(frame.columns, pd.MultiIndex):
        return frame
    names = []
    for fuel, kind in frame.columns:
        if kind == "Actual Consumption":
            names.append(f"{fuel} (consumption)")
        else:
            names.append(fuel)
    frame = frame.copy()
    frame.columns = names
    return frame


def download_generation(config: dict, force: bool) -> dict:
    # Actual generation per production type; used for the supply stack and marginal technology.
    def query(client, zone, start, end):
        frame = client.query_generation(zone, start=start, end=end, psr_type=None)
        return flatten_generation_columns(frame)

    return download_yearly(config, force, "generation", query)


def neighbour_zones(config: dict) -> list[str]:
    """Neighbours of our three zones that we do not already download as a main zone."""
    zones = []
    for neighbours in config["neighbours"].values():
        for zone in neighbours:
            if zone not in config["countries"] and zone not in zones:
                zones.append(zone)
    return zones


def download_crossborder_prices(config: dict, force: bool) -> dict:
    # Neighbour day-ahead prices; price gaps to neighbours tell us when lines are congested.
    def query(client, zone, start, end):
        return client.query_day_ahead_prices(zone, start=start, end=end)

    return download_yearly(config, force, "crossborder_prices", query, zones=neighbour_zones(config))


def fetch_file(url: str, path) -> bool:
    """Download url to path unless it is already cached. Returns True if downloaded."""
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    response = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
    response.raise_for_status()
    path.write_bytes(response.content)
    return True


def read_eex_auction_sheet(source) -> pd.DataFrame:
    """One EEX auction report: header on row 6, one row per auction."""
    frame = pd.read_excel(source, sheet_name=0, header=5)
    frame = frame.rename(columns={
        "Date": "date",
        "Auction Name": "auction",
        "Contract": "contract",
        "Auction Price €/tCO2": "price_eur_t",
    })
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
    frame["price_eur_t"] = pd.to_numeric(frame["price_eur_t"], errors="coerce")
    frame = frame.dropna(subset=["date", "price_eur_t"])
    return frame[["date", "auction", "contract", "price_eur_t"]]


def download_eua(config: dict, force: bool) -> dict:
    # EUA primary auction prices from EEX: yearly files from 2020, the history zip for 2019.
    out_folder = path_from_config(config, "raw") / "eex"
    out_file = out_folder / "eua_auctions.parquet"
    if force:
        for old in list(out_folder.glob("yearly/*.xlsx")) + list(out_folder.glob("archive/*.zip")):
            old.unlink()

    downloaded = 0
    frames = []
    for year in years_in_period(config):
        if year in config["sources"]["eua_years_available"]:
            path = out_folder / "yearly" / f"eua_{year}.xlsx"
            downloaded += fetch_file(config["sources"]["eua"].format(year=year), path)
            frames.append(read_eex_auction_sheet(path))
        else:
            zip_path = out_folder / "archive" / "eex_auctions_2012_2025.zip"
            downloaded += fetch_file(config["sources"]["eua_archive"], zip_path)
            with zipfile.ZipFile(zip_path) as archive:
                member = next(n for n in archive.namelist() if f"report-{year}-data" in n)
                frames.append(read_eex_auction_sheet(io.BytesIO(archive.read(member))))

    auctions = pd.concat(frames).sort_values("date").reset_index(drop=True)
    auctions.to_parquet(out_file)

    per_year = auctions.groupby(auctions["date"].dt.year)["price_eur_t"]
    return {
        "produced": [str(out_file.relative_to(project_root()))],
        "numbers": {
            "auctions": f"{len(auctions):,}",
            "first / last": f"{auctions['date'].min().date()} / {auctions['date'].max().date()}",
            "mean price by year": ", ".join(f"{y}: {m:.1f}" for y, m in per_year.mean().items()),
            "files downloaded": downloaded,
        },
    }


def download_daily_close(config: dict, force: bool, ticker: str, name: str) -> dict:
    """Daily closing prices of one Yahoo Finance ticker, cached as data/raw/fuels/<name>.parquet.

    Starts one month before the project period so the one-day lag has a value on day one.
    """
    out_file = path_from_config(config, "raw") / "fuels" / f"{name}.parquet"
    if out_file.exists() and not force:
        prices = pd.read_parquet(out_file)
        status = "already cached"
    else:
        start = pd.Timestamp(config["period"]["start"]) - pd.DateOffset(months=1)
        end = pd.Timestamp(config["period"]["end"]) + pd.Timedelta(days=1)
        raw = yf.download(ticker, start=start, end=end, progress=False, auto_adjust=False)
        if raw.empty:
            raise SystemExit(f"No data from Yahoo Finance for {ticker}")
        prices = raw["Close"].squeeze().rename("close").to_frame()
        prices.index.name = "date"
        out_file.parent.mkdir(parents=True, exist_ok=True)
        prices.to_parquet(out_file)
        status = "downloaded"

    close = prices["close"]
    return {
        "produced": [str(out_file.relative_to(project_root()))],
        "numbers": {
            "ticker": ticker,
            "trading days": f"{len(close):,}",
            "first / last": f"{close.index.min().date()} / {close.index.max().date()}",
            "mean close by year": ", ".join(
                f"{y}: {m:.1f}" for y, m in close.groupby(close.index.year).mean().items()
            ),
            "file": status,
        },
    }


def download_gas_ttf(config: dict, force: bool) -> dict:
    return download_daily_close(config, force, config["sources"]["gas_ttf"], "ttf")


SUBSTEPS = [
    Substep(
        name="prices",
        title="Day-ahead prices DE_LU, ES, PL (ENTSO-E)",
        commit="Pull day-ahead prices for DE_LU, ES, PL from ENTSO-E",
        run=download_prices,
    ),
    Substep(
        name="load_forecast",
        title="Day-ahead load forecasts (ENTSO-E)",
        commit="Add day-ahead load forecast download",
        run=download_load_forecast,
    ),
    Substep(
        name="wind_solar_forecast",
        title="Day-ahead wind and solar forecasts (ENTSO-E)",
        commit="Add wind and solar forecast download",
        run=download_wind_solar_forecast,
    ),
    Substep(
        name="generation",
        title="Actual generation per production type (ENTSO-E)",
        commit="Add generation per production type download",
        run=download_generation,
    ),
    Substep(
        name="crossborder_prices",
        title="Day-ahead prices of neighbouring zones (ENTSO-E)",
        commit="Add neighbour day-ahead price download",
        run=download_crossborder_prices,
    ),
    Substep(
        name="eua",
        title="EUA primary auction prices (EEX)",
        commit="Add EUA auction price download from EEX",
        run=download_eua,
    ),
    Substep(
        name="gas_ttf",
        title="Dutch TTF gas front-month price (Yahoo Finance)",
        commit="Add TTF gas price download",
        run=download_gas_ttf,
    ),
]

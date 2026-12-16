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
    # Include the year before the period so the one-day lag has a price on 1 January 2019.
    years = years_in_period(config)
    for year in [years[0] - 1] + years:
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


def read_world_bank_coal(path) -> pd.DataFrame:
    """Monthly coal prices (USD/t) from the World Bank 'Monthly Prices' sheet."""
    frame = pd.read_excel(path, sheet_name="Monthly Prices", header=4)
    frame = frame.rename(columns={frame.columns[0]: "month"})
    coal_columns = {"Coal, Australian": "coal_australia", "Coal, South African **": "coal_south_africa"}
    frame = frame[["month"] + list(coal_columns)].rename(columns=coal_columns)
    frame = frame[frame["month"].astype(str).str.match(r"^\d{4}M\d{2}$")]
    frame["month"] = pd.PeriodIndex(frame["month"].str.replace("M", "-"), freq="M").to_timestamp()
    for column in coal_columns.values():
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame.set_index("month")


def download_coal_api2(config: dict, force: bool) -> dict:
    # Daily API2 futures where Yahoo has them; World Bank monthly coal to bridge the rest.
    result = download_daily_close(config, force, config["sources"]["coal_api2"], "api2")

    excel_path = path_from_config(config, "raw") / "worldbank" / "CMO-Historical-Data-Monthly.xlsx"
    if force and excel_path.exists():
        excel_path.unlink()
    fetch_file(config["sources"]["coal_monthly"], excel_path)

    monthly = read_world_bank_coal(excel_path)
    monthly = monthly[monthly.index >= pd.Timestamp(config["period"]["start"]) - pd.DateOffset(months=1)]
    out_file = path_from_config(config, "raw") / "fuels" / "coal_monthly.parquet"
    monthly.to_parquet(out_file)

    result["produced"].append(str(out_file.relative_to(project_root())))
    result["numbers"]["monthly coal months"] = f"{len(monthly)} ({monthly.index.min():%Y-%m} to {monthly.dropna().index.max():%Y-%m})"
    return result


def download_ecb_rate(config: dict, force: bool, name: str, column: str) -> dict:
    """One ECB euro reference rate (foreign currency per EUR), cached as data/raw/fx/<name>.parquet."""
    folder = path_from_config(config, "raw") / "fx"
    csv_path = folder / f"ecb_{name}.csv"
    if force and csv_path.exists():
        csv_path.unlink()
    # One month early, so the one-day lag has a value on day one.
    start = (pd.Timestamp(config["period"]["start"]) - pd.DateOffset(months=1)).date()
    end = config["period"]["end"]
    url = f"{config['sources'][name]}?startPeriod={start}&endPeriod={end}&format=csvdata"
    fetch_file(url, csv_path)

    raw = pd.read_csv(csv_path, parse_dates=["TIME_PERIOD"])
    rates = raw.rename(columns={"TIME_PERIOD": "date", "OBS_VALUE": column})
    rates = rates.set_index("date")[[column]].dropna().sort_index()
    out_file = folder / f"{name}.parquet"
    rates.to_parquet(out_file)

    rate = rates[column]
    return {
        "produced": [str(out_file.relative_to(project_root()))],
        "numbers": {
            "days": f"{len(rate):,}",
            "first / last": f"{rate.index.min().date()} / {rate.index.max().date()}",
            "mean by year": ", ".join(f"{y}: {v:.3f}" for y, v in rate.groupby(rate.index.year).mean().items()),
        },
    }


def download_eurusd(config: dict, force: bool) -> dict:
    # USD per EUR, needed to turn coal prices into EUR.
    return download_ecb_rate(config, force, "eurusd", "usd_per_eur")


def download_eurpln(config: dict, force: bool) -> dict:
    # PLN per EUR, needed because ENTSO-E has PL prices in PLN until 19 Nov 2019.
    return download_ecb_rate(config, force, "eurpln", "pln_per_eur")


def download_policy_events(config: dict, force: bool) -> dict:
    # Event days with surprises to Jul 2024, plus our own dated list for Aug 2024 onward.
    raw_folder = path_from_config(config, "raw") / "kaenzig"
    excel_path = raw_folder / "carbon-policy-surprises-update.xlsx"
    if force and excel_path.exists():
        excel_path.unlink()
    fetch_file(config["sources"]["policy_surprises"], excel_path)

    daily = pd.read_excel(excel_path)
    known = daily[daily["event_day"] == 1].copy()
    known = known.rename(columns={"event_desc": "description", "cp_surprise_base": "surprise"})
    known["source"] = "Bauer, Kaenzig and Rudebusch (2026)"
    known["date_checked"] = "yes"
    known = known[["date", "description", "surprise", "source", "date_checked"]]

    recent = pd.read_csv(project_root() / config["sources"]["policy_events_recent"], parse_dates=["date"])
    recent = recent[recent["date"] > known["date"].max()]
    recent["surprise"] = float("nan")  # computed later from EUA price moves
    recent["source"] = "own list from EU sources"
    recent = recent[["date", "description", "surprise", "source", "date_checked"]]

    events = pd.concat([known, recent]).sort_values("date").reset_index(drop=True)
    period_start = pd.Timestamp(config["period"]["start"])
    in_period = events[events["date"] >= period_start]

    out_file = raw_folder / "policy_events.parquet"
    events.to_parquet(out_file)
    return {
        "produced": [str(out_file.relative_to(project_root()))],
        "numbers": {
            "events in total": len(events),
            "events in our period": len(in_period),
            "with surprise value": int(in_period["surprise"].notna().sum()),
            "need surprise later": int(in_period["surprise"].isna().sum()),
            "dates not double-checked": int((in_period["date_checked"] == "no").sum()),
            "first / last": f"{events['date'].min().date()} / {events['date'].max().date()}",
        },
    }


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
    Substep(
        name="coal_api2",
        title="API2 coal price, daily plus World Bank monthly (Yahoo Finance, World Bank)",
        commit="Add API2 coal price download with World Bank monthly backup",
        run=download_coal_api2,
    ),
    Substep(
        name="policy_events",
        title="Carbon policy events and surprises (Kaenzig update, EU sources)",
        commit="Add carbon policy event list and surprise download",
        run=download_policy_events,
    ),
    Substep(
        name="eurusd",
        title="EUR/USD reference rate (ECB)",
        commit="Add ECB EUR/USD rate for coal prices",
        run=download_eurusd,
    ),
    Substep(
        name="eurpln",
        title="EUR/PLN reference rate (ECB)",
        commit="Add ECB EUR/PLN rate for early Polish prices",
        run=download_eurpln,
    ),
]

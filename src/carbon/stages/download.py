"""Stage 1: download raw data and cache it under data/raw.

Raw files keep the timestamps exactly as the source returns them.
Conversion to UTC happens in the clean stage.
"""

import os

import pandas as pd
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


# ---------------------------------------------------------------------------
# Sub-step: day-ahead prices
# ---------------------------------------------------------------------------

def download_prices(config: dict, force: bool) -> dict:
    client = entsoe_client()
    out_folder = path_from_config(config, "raw") / "entsoe" / "prices"

    downloaded, skipped, missing = 0, 0, []
    rows_per_zone = {}

    for zone in config["countries"]:
        timezone = ZONE_TIMEZONES[zone]
        rows_per_zone[zone] = 0

        for year in years_in_period(config):
            path = out_folder / f"{zone}_{year}.parquet"

            if path.exists() and not force:
                rows_per_zone[zone] += len(pd.read_parquet(path))
                skipped += 1
                continue

            start, end = year_window(config, year, timezone)
            console.print(f"  prices {zone} {year} ...")
            try:
                series = client.query_day_ahead_prices(zone, start=start, end=end)
            except NoMatchingDataError:
                missing.append(f"{zone} {year}")
                continue

            rows_per_zone[zone] += save_series(series, path)
            downloaded += 1

    numbers = {f"rows {zone}": f"{rows:,}" for zone, rows in rows_per_zone.items()}
    numbers["files downloaded / already cached"] = f"{downloaded} / {skipped}"
    if missing:
        numbers["no data"] = ", ".join(missing)

    return {
        "produced": [f"{out_folder.relative_to(project_root())}/<zone>_<year>.parquet"],
        "numbers": numbers,
    }


SUBSTEPS = [
    Substep(
        name="prices",
        title="Day-ahead prices DE_LU, ES, PL (ENTSO-E)",
        commit="Pull day-ahead prices for DE_LU, ES, PL from ENTSO-E",
        run=download_prices,
    ),
]
